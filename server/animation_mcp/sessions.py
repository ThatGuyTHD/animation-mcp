"""Per-request session routing, optimistic revisions and atomic durable state."""

from __future__ import annotations
import atexit
import contextvars
import functools
import hashlib
import inspect
import json
import os
import re
import threading
import uuid
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

from pydantic import Field

current = contextvars.ContextVar("animmcp_session", default=None)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _implementation_hash():
    from .paths import resource_dir

    sources = list(Path(__file__).resolve().parent.rglob("*.py"))
    sources += list(resource_dir("blender").glob("*.py"))
    sources += [resource_dir("roblox") / name for name in
                ("AnimationIO.luau", "CuePlayer.luau", "CueBindingsExample.luau")]
    checksum = hashlib.sha256()
    for source in sorted(sources, key=lambda p: p.name):
        checksum.update(source.name.encode())
        checksum.update(source.read_bytes())
    return checksum.hexdigest()


IMPLEMENTATION_HASH = _implementation_hash()


def state_dir():
    from .paths import workspace

    default = workspace() / "exports" / ".sessions"
    return Path(os.environ.get("ANIMMCP_STATE_DIR", str(default)))


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("w", encoding="utf-8") as stream:
            json.dump(data, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        # Windows readers and indexers can briefly hold the destination without
        # delete sharing. Keep the complete old JSON in place and retry only
        # those transient sharing/lock violations, never arbitrary permissions.
        for attempt in range(7):
            try:
                os.replace(temp, path)
                break
            except PermissionError as error:
                if getattr(error, 'winerror', None) not in (32, 33) or attempt == 6:
                    raise
                time.sleep(.01 * 2 ** attempt)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def file_lock(session_id):
    path = state_dir() / (session_id + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        deadline = time.monotonic() + 30
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise TimeoutError("Session is busy in another MCP process")
                time.sleep(0.05)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class SessionProxy:
    def __init__(self, registry):
        object.__setattr__(self, "_registry", registry)

    def __getattr__(self, key):
        return getattr(self._registry.resolve(None), key)

    def __setattr__(self, key, value):
        setattr(self._registry.resolve(None), key, value)


# Tools whose reply keeps the whole provenance record (source hash, visual and runtime review).
# Every other reply carries the session id and revision only: across 4,295 recorded calls the
# 64-character hash and two "not_reviewed" objects were repeated on each one and read on none.
FULL_PROVENANCE = {"get_session_status", "record_motion_review"}


# Tools that change the clip. Each takes review=true (and look=...) to answer with the review of
# what it just made, so an edit and its check are one call: the recorded sessions spent 735 calls on
# solve_animation and 748 on critique_motion and render_preview, nearly all straight after an edit.
REVIEWABLE = {
    "author_poses", "edit_pose", "edit_poses", "set_polish", "add_markers", "update_marker", "remove_markers",
    "add_hit_pause", "add_barrage", "set_plan", "add_beat", "update_beat", "remove_beat", "set_steps", "set_keying",
    "set_automation", "hold_gaze", "lock_feet", "plant_feet_world", "set_root_motion", "set_ik_targets",
    "apply_motion_path", "apply_pose_sequence", "apply_pose_fragments", "add_overlay", "apply_timing_profile",
    "apply_style_modifiers", "compose_move", "retime_animation", "resample_animation", "add_pose_layer",
    "add_motion_layer", "condition_loop", "trim_animation", "make_loop", "ground_legs", "set_span_tags",
    "set_object_constraints", "set_scene_context", "assemble_sequence", "repair_animation", "restore_revision",
}
# Of those, the ones that replace the whole clip, so it does not matter how the one before was made.
ANY_CLIP = {"author_poses", "set_plan", "compose_move", "restore_revision", "assemble_sequence"}
REVIEW_PARAMS = [  # said briefly: these two descriptions are repeated in every editing tool's schema
    ("review", Annotated[bool, Field(description="also solve and return this revision's review (new or worse "
                                                 "findings, a line each)")], False),
    ("look", Annotated[str, Field(description="also return a picture: 'keys', 'strip' or 'motion' ('+' joins them)")],
     ""),
]


class Plain(str):
    """A tool reply that is already text for reading (a table, a list of lines): it is sent as it
    is, with one last line naming the session and revision, instead of inside a JSON string."""


def dense(data) -> str:
    """JSON for a reader that pays per character: no indentation, one top-level key per line, and
    one line per item for a long list of objects or of lines, so a finding or a beat is still found by eye."""
    if not isinstance(data, dict):
        return json.dumps(data, default=str)
    lines = []
    for key, value in data.items():
        whole = json.dumps(value, default=str)
        if isinstance(value, list) and len(whole) > 160 and value and (
                all(isinstance(v, (dict, list)) for v in value)
                or all(isinstance(v, str) for v in value) and max(map(len, value)) > 60):  # lines, not names
            whole = "[\n  " + ",\n  ".join(json.dumps(v, default=str) for v in value) + "]"
        lines.append(json.dumps(str(key)) + ": " + whole)
    return "{" + ",\n ".join(lines) + "}"


def said(metadata: dict) -> str:
    """The session facts as the last line of a text reply."""
    return " ".join(f"{k}={v}" for k, v in metadata.items() if not isinstance(v, (dict, list)))


def result_metadata(session, tool: str) -> dict:
    """What a tool reply says about its session: id and revision; a review someone recorded; the
    full record for the tools in FULL_PROVENANCE."""
    full = session.provenance()
    # ANIMMCP_REPLY_PROVENANCE=full: every reply carries the whole record again, for scripts written
    # when it did (the older build_* and record_* scripts read source_hash from each reply)
    if tool in FULL_PROVENANCE or os.environ.get("ANIMMCP_REPLY_PROVENANCE", "").strip().lower() == "full":
        return full
    out = dict(session_id=full["session_id"], revision=full["revision"])
    for key in ("visual_review", "runtime_review"):
        if (full.get(key) or {}).get("status") not in (None, "not_reviewed"):
            out[key] = full[key]
    return out


class Registry:
    def __init__(self, factory):
        self.factory = factory
        self.live = {}
        self.lock = threading.RLock()
        atexit.register(self.shutdown)

    def resolve(self, session_id):
        active = current.get()
        if active is not None and (not session_id or session_id == active.session_id):
            return active
        with self.lock:
            if session_id:
                session_id = self.full_id(session_id)
                if session_id not in self.live:
                    path = state_dir() / (session_id + ".json")
                    if not path.is_file():
                        raise ValueError("Session does not exist; call create_rig_session")
                    obj = self.factory(session_id=session_id)
                    obj.restore(json.loads(path.read_text(encoding="utf-8")))
                    self.live[session_id] = obj
                return self.live[session_id]
            if len(self.live) == 1:
                return next(iter(self.live.values()))
            if not self.live:
                raise ValueError("Call create_rig_session first, or resume with a saved session_id")
            raise ValueError("Multiple sessions are open; pass session_id explicitly")

    def full_id(self, session_id: str) -> str:
        """A session id, or the unique id that starts with these characters (6 or more): every
        reply prints the whole id, and a call may name the session by its first characters. Never a
        guess: two matches, or none, is an error."""
        if re.fullmatch(r"[a-f0-9]{32}", session_id):
            return session_id
        if not re.fullmatch(r"[a-f0-9]{6,31}", session_id):
            raise ValueError("Invalid session_id: pass the 32-character id, or its first 6 or more characters")
        found = {key for key in self.live if key.startswith(session_id)}
        found |= {path.stem for path in state_dir().glob(session_id + "*.json") if re.fullmatch(r"[a-f0-9]{32}", path.stem)}
        if len(found) != 1:
            raise ValueError(f"session_id '{session_id}' matches {len(found)} sessions"
                             + (f": {sorted(found)}" if found else "; list_sessions shows the saved ones"))
        return found.pop()

    def persist(self, session):
        session.storage_generation += 1
        data = session.record()
        data["source_hash"] = session.provenance()["source_hash"]
        revision = state_dir() / session.session_id / f"r{session.revision}.json"
        existed = revision.exists()
        atomic_json(revision, data)
        try:
            atomic_json(state_dir() / (session.session_id + ".json"), data)
        except Exception:
            if not existed:  # the record still names the revision before; leave no file claiming this one
                revision.unlink(missing_ok=True)
            raise

    review_hook = None  # the server sets it: (review, look) -> (lines, images) for the session in context

    def wrap(self, fn, create=False):
        """fn as a tool on a session. create: True always starts a new one, "auto" starts one when the
        call names none."""
        sig = inspect.signature(fn, eval_str=True)
        starts = create
        reviewable = fn.__name__ in REVIEWABLE
        extra = [
            inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=default, annotation=annotation)
            for name, annotation, default in (REVIEW_PARAMS if reviewable else [])
        ] + [
            inspect.Parameter(
                "session_id", inspect.Parameter.KEYWORD_ONLY, default=None, annotation=str | None
            ),
            inspect.Parameter(
                "expected_revision",
                inspect.Parameter.KEYWORD_ONLY,
                default=None,
                annotation=int | None,
            ),
        ]

        @functools.wraps(fn)
        def call(*args, session_id=None, expected_revision=None, **kwargs):
            # review and look belong to the editing tools; any other tool's own arguments pass through
            review = kwargs.pop("review", False) if reviewable else False
            look = kwargs.pop("look", "") if reviewable else ""
            create = starts is True or starts == "auto" and not session_id
            if create:
                if session_id:
                    raise ValueError(
                        "create_rig_session always creates a new session; resume by passing the id to another tool"
                    )
                session = self.factory(session_id=uuid.uuid4().hex)
            else:
                session = self.resolve(session_id)
            with session.lock, file_lock(session.session_id):
                path = state_dir() / (session.session_id + ".json")
                saved_revision = None
                if not create and path.is_file():
                    latest = json.loads(path.read_text(encoding="utf-8"))
                    if latest.get("storage_generation", 0) != session.storage_generation:
                        if latest["revision"] != session.revision and session.engine:
                            session.engine.close()
                            session.engine = None
                        session.restore(latest)
                    saved_revision = latest["revision"]
                # Opening a session saved by other code bumps its revision (same plan, new solve).
                # The saved revision still names that plan until it changes.
                restored = getattr(session, "restored_revision", None)
                if expected_revision is not None and expected_revision != session.revision and not (
                        restored is not None and expected_revision == restored and session.revision == restored + 1):
                    raise ValueError(
                        f"Revision conflict: expected {expected_revision}, current {session.revision}. Read get_plan and reapply the edit."
                    )
                if saved_revision is not None and saved_revision != session.revision:
                    # Save the bumped revision before anything edits it, so the next revision's
                    # parent exists on disk as this plan (edit results diff against it).
                    self.persist(session)
                before = session.record()
                token = current.set(session)
                try:
                    if reviewable and session.plan is not None and session.plan.sheet and fn.__name__ not in ANY_CLIP:
                        raise ValueError(f"this clip was made with animate, so {fn.__name__} cannot change it: use edit "
                                         "(set, add, insert, remove, speed, mirror)")
                    result = fn(*args, **kwargs)
                    if session.plan:
                        errors = session.plan.validate()
                        if errors:
                            raise ValueError("; ".join(errors))
                    images = []
                    if review or look:  # before the save: the review's ledger belongs to this revision
                        lines, images = self.review_hook(review, look)
                        if isinstance(result, dict):
                            result = {**result, "review": lines}
                        elif isinstance(result, str) and not isinstance(result, Plain):
                            try:
                                data = json.loads(result)
                            except json.JSONDecodeError:
                                data = {"result": result}
                            result = json.dumps({**(data if isinstance(data, dict) else {"items": data}),
                                                 "review": lines}, default=str)
                    metadata = result_metadata(session, fn.__name__)
                    notes = getattr(session, "result_notes", None)
                    if notes is not None:
                        metadata = {**notes(), **metadata}
                    self.persist(session)
                    if create:
                        with self.lock:
                            self.live[session.session_id] = session
                    if isinstance(result, Plain):
                        result = Plain(result + "\n" + said(metadata))
                    elif isinstance(result, dict):
                        result = {**result, **metadata}
                    elif isinstance(result, str):
                        try:
                            data = json.loads(result)
                        except json.JSONDecodeError:
                            data = {"result": result}
                        if fn.__name__ == "get_plan":
                            data = {"plan": data}
                        result = dense({**data, **metadata} if isinstance(data, dict)
                                       else {"items": data, **metadata})
                    elif isinstance(result, list):
                        # images first, then one JSON object: the tool's own text with the session
                        # facts in it (two objects back to back cannot be parsed)
                        last = result[-1] if result and isinstance(result[-1], str) else None
                        try:
                            data = json.loads(last) if last is not None and not isinstance(last, Plain) else None
                        except json.JSONDecodeError:
                            data = None
                        if isinstance(data, dict):
                            result[-1] = dense({**data, **metadata})
                        elif isinstance(last, Plain):
                            result[-1] = Plain(last + "\n" + said(metadata))
                        else:
                            result.append(dense(metadata))
                    if images:  # pictures first, then the text they belong to
                        result = [*images, dense(result) if isinstance(result, dict) else result]
                    return result
                except Exception:
                    session.restore(before)
                    if session.engine:
                        session.engine.close()
                        session.engine = None
                    if create:
                        self.live.pop(session.session_id, None)
                    raise
                finally:
                    current.reset(token)

        call.__signature__ = sig.replace(parameters=list(sig.parameters.values()) + extra)
        call.__annotations__ = {
            p.name: p.annotation for p in call.__signature__.parameters.values()
        }
        call.__annotations__["return"] = sig.return_annotation
        return call

    def shutdown(self):
        for session in list(self.live.values()):
            if session.engine:
                session.engine.close()
