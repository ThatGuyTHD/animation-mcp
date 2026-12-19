"""The tools an AI animates with: ideas, animate, look, edit, vary, react."""

from __future__ import annotations

import copy
import json
import os
import re
import uuid
from typing import Any, Optional

from ..compiler import compile_plan
from ..schemas import Plan
from ..sessions import Plain, atomic_json, state_dir
from . import changes as CH
from . import draw as D
from . import edit as ED
from . import fx as FX
from . import ideas as ID
from . import notes as N
from . import react as RE
from . import sheet as SH
from . import strikes as ST
from . import words as W

WEAPONS = {"dagger": 1.8, "knife": 1.6, "katana": 4.2, "sword": 4.0, "greatsword": 5.4, "staff": 5.5, "spear": 6.0, "axe": 3.6, "scythe": 5.0, "bat": 3.2}
ON_PLAN = ("name", "fps", "loop", "priority")  # what a clip document says that the plan itself holds


def safe_name(name: str) -> str:
    """A clip name that is also a file and an instance name."""
    out = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name).strip()).strip("_.")
    return out[:100] or "clip"


_read: dict[str, tuple[float, str, Optional[dict[str, Any]]]] = {}  # saved session -> when it was written, its clip's name and chart


def _saved(path) -> tuple[str, Optional[dict[str, Any]]]:
    """The clip a saved session holds. Read once: some are megabytes, and this is asked on every reply."""
    when = path.stat().st_mtime
    known = _read.get(path.stem)
    if known is None or known[0] != when:
        plan = json.loads(path.read_text(encoding="utf-8")).get("plan") or {}
        known = _read[path.stem] = (when, str(plan.get("name", "")), plan.get("sheet") or None)
    return known[1], known[2]


def recent_clips(limit: int = 6, skip: str = "", name: str = "") -> list[tuple[str, dict[str, Any]]]:
    """(name, clip document) of the last clips made with animate, newest first; not other versions of ``name``."""
    out: list[tuple[str, dict[str, Any]]] = []
    try:
        paths = sorted((p for p in state_dir().glob("*.json") if re.fullmatch(r"[a-f0-9]{32}", p.stem)), key=lambda p: -p.stat().st_mtime)
    except OSError:
        return out
    mine = name.lower()
    for path in paths[:24]:
        if path.stem == skip:
            continue
        try:
            called, chart = _saved(path)
        except (OSError, ValueError, AttributeError):
            continue
        other = called.lower()
        if not chart or mine and (other.startswith(mine) or mine.startswith(other)):
            continue
        if any(n.lower() == other for n, _ in out):
            continue
        out.append((called, chart))
        if len(out) >= limit:
            break
    return out


def weapon(spec) -> Optional[dict[str, Any]]:
    """A held weapon as the pictures draw it."""
    if not spec:
        return None
    if isinstance(spec, dict):
        hand = str(spec.get("hand", "r"))[:1].lower()
        length = spec.get("length", WEAPONS.get(str(spec.get("kind", "")).lower(), 4.0))
        if hand not in ("r", "l") or not SH._num(length) or not 0.2 <= length <= 20:
            raise ValueError("item is a name ('katana') or {\"hand\": \"r\" | \"l\", \"length\": studs}")
        return dict(hand=hand, length=float(length))
    return dict(hand="r", length=WEAPONS.get(str(spec).lower(), 4.0))


def register(mcp, registry, S, session_tool, auto_session_tool, export_root):
    from mcp.server.fastmcp import Image

    def solved():
        plan = S.require_plan()
        prog, bake = S.ensure_solved()
        return plan, prog, bake, S.lib.rig(plan.rig)

    def item_of(plan, rig):
        own = {j for j, part in rig.raw.get("parts", {}).items() if j in rig.joints}
        from ..body_pose import anatomy

        a = anatomy(rig)
        body = {j for limb in a.limbs.values() for j in (*limb.joints, limb.effector)} | {a.head, a.chest, a.pelvis, *a.spine, *a.neck}
        if own - body:
            return None  # the rig carries its own
        return weapon((plan.sheet or {}).get("item"))

    def chart_of(plan, prog, rig):
        if not plan.sheet:
            return None
        from .bridge import performance

        return performance(rig, prog.sheet)[0]

    def preview_path(plan, name):
        return os.path.join(export_root(), plan.name, "preview", f"{plan.name}_{name}")

    def pictures(what: str, views=None, frames=None, pose="", others=()):
        plan, prog, bake, rig = solved()
        if not D.available():  # no numpy: the older flat pictures
            from ..review_render import render_review

            files = render_review(rig, prog, bake, os.path.join(export_root(), plan.name, "preview"), plan.name, views=["three_quarter", "side"])
            return [Image(path=files["review_sheet"])]
        from . import pictures as P

        item = item_of(plan, rig)
        path = preview_path(plan, what + ".png")
        if pose and pose not in prog.beat_frames:
            raise ValueError(f"no pose '{pose}'; there are {', '.join(prog.beat_frames)}")
        if what == "keys":
            P.keys(rig, prog, bake, path, views=tuple(views or ("game", "side")), frames=frames, item=item, others=others, chart=chart_of(plan, prog, rig))
        elif what == "action":
            around = prog.beat_frames.get(pose) if pose else None
            P.keys(rig, prog, bake, path, views=tuple(views or ("game", "side")), frames=frames or P.action_frames(prog, bake, around), item=item,
                   others=others, cols=7)
        elif what == "strip":
            P.strip(rig, prog, bake, path, view=(views or ["game"])[0], frames=frames, item=item)
        elif what == "arcs":
            P.arcs(rig, prog, bake, path, views=tuple(views or ("game", "side")), item=item, frames=frames)
        elif what == "pose":
            P.turnaround(rig, prog, bake, path, prog.beat_frames[pose] if pose else max(0, min(bake.frames - 1, (frames or [0])[0])), item=item)
        else:
            raise ValueError("look at keys, action, strip, arcs, pose, chart, numbers, hits, viewer or video")
        return [Image(path=path)]

    def words_about(limit=6) -> str:
        plan, prog, bake, rig = solved()
        if not plan.sheet:
            return f"{plan.name}: {bake.frames} frames, {(bake.frames - 1) / bake.fps:.2f} s. Made with the older tools; review_motion reviews it."
        from .bridge import performance

        sheet, perf, puppet = performance(rig, prog.sheet)
        again = ID.repeats(plan.sheet, recent_clips(skip=S.session_id, name=plan.name))
        return N.text(sheet, perf, puppet, rig, bake, limit, again, travel=plan.sheet.get("travel", "clip"))

    def reply(look: str, before: str = "", was=None):
        wanted = [w for w in re.split(r"[+, ]+", (look or "").strip().lower()) if w and w != "none"]
        images = [im for w in wanted for im in (both(was) if w in ("both", "before", "compare") and was else pictures(w))]
        return [*images, Plain(before + words_about())]

    def both(was):
        """The clip before an edit and after it, the same moments one over the other."""
        plan, prog, bake, rig = solved()
        if not D.available():
            return pictures("keys")
        from . import pictures as P
        from .bridge import performance

        old, old_bake = was
        marks = CH.anchors(performance(rig, old.sheet)[0], performance(rig, prog.sheet)[0])
        shown = P.choose(prog, bake, 7)[:7]
        path = preview_path(plan, "both.png")
        P.rows([(f"before\n{old_bake.frames} frames", rig, old, old_bake), (f"after\n{bake.frames} frames", rig, prog, bake)], path, item=item_of(plan, rig),
               panel=(196, 224), frames=[[CH.partner(marks, f) for f in shown], shown])
        return [Image(path=path)]

    def adopt(doc: dict[str, Any], plan: Plan):
        plan.sheet = {k: v for k, v in doc.items() if k not in ON_PLAN and not k.startswith("_") and v not in (None, [], "", {})}
        compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()

    def document(plan=None) -> dict[str, Any]:
        plan = plan or S.require_plan()
        if not plan.sheet:
            raise ValueError("this clip was not made with animate: it has no pose chart. Change it with edit_poses (more_tools), or make it anew with animate.")
        doc = copy.deepcopy(plan.sheet)
        doc.update(name=plan.name, fps=plan.fps, loop=plan.loop, priority=plan.priority)
        doc["poses"] = ED.settle(doc["poses"])
        return doc

    def other(session_id: str):
        return registry.resolve(registry.full_id(str(session_id)))

    # ------------------------------------------------------------------ animate
    @auto_session_tool()
    def animate(
        name: str,
        poses: list[dict[str, Any]],
        style: Any = "anime",
        fx: Optional[list[Any]] = None,
        rig: str = "r6_classic",
        loop: bool = False,
        item: Any = None,
        after: str = "",
        bpm: Optional[float] = None,
        travel: str = "clip",
        parts: str = "all",
        fps: int = 60,
        priority: str = "Action",
        look: str = "keys",
        direction: Optional[dict[str, Any]] = None,
        events: Optional[list[dict[str, Any]]] = None,
        hooks: Optional[dict[str, Any]] = None,
    ) -> Any:
        """Make an animation from a timing chart of poses, and see it. Makes a new session (or replaces the clip of the
        session_id given) and returns a picture and notes. Look hard at the picture, then edit.

        A pose says how it is reached and what the body does in it. What it leaves out stays as it was.
        For dynamics, hooks and script events call performance_guide(). Example: direction={"profile":"grounded","mass":85},
        hooks={"palm":{"joint":"RightHand","offset":[0,-0.2,0]}}, events=[{"name":"Dust","at":"hit","hook":"palm","frames":12}].
        Use inspect_performance to measure the result and install_performance to wire it into Studio.
        {"id": "coil", "in": 24, "move": "slow", "hold": 8, "body": "wind_r*1.2 low", "r_arm": "cocked", "l_arm": "reach", "legs": "fight_l", "head": "glare"},
        {"id": "hit", "in": 4, "move": "strike", "stop": 8, "hold": 10, "hit": "r_hand", "go": [0, 2.5], "body": ["throw_r", {"lean": 28}], "r_arm": "punch_high", "l_arm": "pulled", "legs": "lunge_l"}

        TIME, in frames at 60 a second: in (to get there), stop (frozen on a hit), hold (staying). move is how it gets there:
        ease, slow, drift, flight, float, settle, pop, whip, strike, snap, slam, leap, fall, cut. Arms and head follow through, holds breathe
        and hits jolt by themselves; style says how much: anime, battleground, natural, heavy, snappy, cartoon, floaty, feral, stepped,
        robot, exact, or {"base": "anime", "over": 1.5}. timing gives parts their own time: {"body": -2 (early), "l_arm": 4 (late), "r_arm": {"in": 3}}.
        breakdown: true is a pose only the parts it names go through (a fist going over the top); the rest of the body carries on to the next.

        BODY: each part takes words, numbers, or a list of both. Words combine and scale: "wind_r*1.3 low". vocabulary() lists all 130.
        body (torso over the feet): square tall wind_r throw_r side_on_r turn_r tilt_r slip_r lean_in lean_back arch hunch bow low deep dive fold
          snap_back sag coil; or {turn, lean, tilt: degrees + right, forward, right; right, forward, drop: studs}
        arms (both), r_arm, l_arm: guard lead block cocked chamber hip swept overhead punch hook upper slam palm reach point claw sky wide wings across
          draw folded akimbo prayer behind fling limp...; or {"aim": [right, up, forward], "reach": 0.15 (fist at shoulder)..1..1.4 (stretched)};
          or {"at": [right, up, forward]} a point in studs from the floor. "blade": [right, up, forward] in an arm points its weapon
        legs: stand easy fight_l stride_l lunge_l deep_l wide horse crouch kneel_r cross_r back_r knee_r kick_r kick_high_r kick_round_r axe_r stomp_r
          hang tuck trail leap_r split_r...; r_foot, l_foot: [right, forward] on the floor, or "stay"; r_leg, l_leg: kick, knee, or {"aim", "reach"}
        head: looks ahead by itself; down up back look_r cock_r glare..., or a point [right, up, forward]
        go: [right, forward] or [right, up, forward], where the character has got to; up leaves the floor, gravity is automatic
          For a jump, use move "flight" from lift through touchdown, with go on each key. Tuck a bent leg below the hip first,
          extend near the apex and compress after contact. Try ideas("spinning jump kick into a corkscrew backflip").
        face, flip, roll: degrees the whole character is turned, counting on (720 = two spins; flip -360 = a backflip)
        like: an earlier pose's body again.   hit: what lands (r_hand, l_foot, hands, item).   marks: ["SFX:whoosh"] events.
        _r words are right-sided (wind_r then throw_r = a right punch); every _r has an _l.

        fx on a pose or the clip add motion over the poses: shake, impact, recoil, breathe, pant, sway, hover, bob, stride (walk, run), spin, jump,
        circle, flail, stagger, laugh, nod, headshake, twitch, glitch, stepped, math (any formula on any control): {"fx": "shake", "from": "coil",
        "to": "hit", "grow": true}. A repeat among the poses makes a rush: {"repeat": 8, "poses": [...], "mirror": true, "faster": 0.9, "vary": 0.4}.

        rig: r6_classic, r6_sword (a blade it can turn in its hand), r15_native, or the session's own measured rig. loop: the last pose runs back into the first (give the first an "in").
        item: "katana", "staff"... drawn in the right hand. after: a session whose ending this starts from (combos). bpm: times may be beats ("1b").
        travel "game": the game's code moves the character along go (needed if it ends away from where it began). parts "upper" (or "arms", "r_arm"):
        only that much of the body, so it plays over walking and running.

        GOOD CLIPS: one idea each. A pose before the action that goes the other way. 2-5 frames into a hit, then stop and hold so it is seen. Big
        differences between neighbours. Some moves slow, some instant. Both arms, the hips and the head all do something. An opening and an ending
        unlike the last clip's. A move people know follows its real key poses, in order."""
        if not isinstance(poses, list) or not poses:
            raise ValueError("animate needs poses: a list of pose objects (guide('animate') has whole clips)")
        if S.storage_generation == 0 and S.plan is None:  # older forks can have a saved plan at generation zero
            S.rig_name = rig or "r6_classic"
        elif rig not in ("", "r6_classic", S.rig_name):
            raise ValueError(f"that session animates '{S.rig_name}'; leave session_id out to start one on '{rig}'")
        if fps not in (24, 30, 48, 60, 120):
            raise ValueError("fps is 60 (default), 30, 24, 48 or 120")
        if travel not in ("clip", "game"):
            raise ValueError("travel is 'clip' (the animation moves the body) or 'game' (the game's code moves the character)")
        weapon(item)
        S.lib.rig(S.rig_name)
        S.fps = fps
        poses = list(poses)
        if after:
            source = other(after)
            if source.plan is None or not source.plan.sheet:
                raise ValueError("after names a session made with animate")
            poses.insert(0, {"id": "from", **ED.ending(document(source.plan))})
        parts = SH.read_parts(parts)
        doc = dict(style=style, poses=ED.settle(poses, ID.house()["poses"]), fx=fx or [], bpm=bpm, item=item, travel=travel if travel != "clip" else None,
                   parts=parts if parts != "all" else None, direction=direction, events=events, hooks=hooks)
        adopt(doc, Plan(name=safe_name(name), rig=S.rig_name, fps=fps, loop=bool(loop), priority=priority))
        return reply(look)

    @mcp.tool()
    def performance_guide() -> str:
        """Motion direction, contact, force, FK, spatial event and Roblox integration examples."""
        from ..paths import resource_dir
        return (resource_dir("assets") / "docs" / "performance.md").read_text(encoding="utf-8")

    @session_tool()
    def inspect_performance(at: Optional[list[Any]] = None) -> dict:
        """Measure actual FK toe drift, floor penetration, peak steps, hitstop and named hook transforms.
        at: optional list of pose ids, pose+offset or frames to sample. Transforms are relative to the
        rig root, in studs and XYZW quaternions. Verify the rendered motion as well."""
        from .score import report
        plan, prog, bake, rig = solved()
        if not plan.sheet:
            raise ValueError("inspect_performance requires an animate chart")
        return report(rig, prog, bake, at)

    # ------------------------------------------------------------------ edit
    @session_tool()
    def edit(
        set: Optional[dict[str, Any]] = None,
        add: Optional[dict[str, float]] = None,
        insert: Optional[list[dict[str, Any]]] = None,
        remove: Optional[list[str]] = None,
        speed: Optional[float] = None,
        mirror: bool = False,
        poses: Optional[list[str]] = None,
        look: str = "keys",
    ) -> Any:
        """Change a clip made with animate, and see it. Only what is named changes, and it says what did; restore_revision() undoes.
        set: {"hit.in": 3, "hit.body.lean": 30, "coil.r_arm": "cocked_high", "hit.timing.l_arm": 3 (frames late), "end": {a whole pose}, "style": "heavy",
        "style.over": 1.5, "fx": [...], "loop": true, "travel": "game"}; null takes a field away.
        add: {"hit.body.turn": -12, "coil.hold": 6, "jump.go.up": 0.5} adds to numbers.
        insert: [{"after": "coil", "id": "...", ...a pose}] (or "before"). remove: pose ids. speed: 1.25 = a quarter faster (for poses, if named).
        mirror: swap left and right. look: the picture to return: keys, both (before and after), action (frame by frame through the hit), arcs, strip, or none."""
        doc = document()
        if not any((set, add, insert, remove, speed, mirror)):
            raise ValueError("edit needs something to change: set, add, insert, remove, speed or mirror")
        _, old, old_bake, rig = solved()
        if set and isinstance(set.get("poses"), list):
            doc["poses"] = ED.settle(set["poses"], ID.house()["poses"])
        for path, value in (set or {}).items():
            if path != "poses":
                ED.put(doc, path, value)
        for path, value in (add or {}).items():
            ED.nudge(doc, path, value)
        for pose in insert or []:
            if not isinstance(pose, dict):
                raise ValueError("insert is a list of poses, each with 'after' or 'before' naming another")
            ED.insert(doc, pose)
        for ident in remove or []:
            doc["poses"].pop(ED.index(doc, ident))
        if not doc["poses"]:
            raise ValueError("that would leave no poses")
        if speed is not None:
            ED.faster(doc, speed, poses)
        if mirror:
            ED.mirror(doc)
        weapon(doc.get("item"))
        plan = copy.deepcopy(S.require_plan())
        plan.name, plan.loop = safe_name(doc.get("name", plan.name)), bool(doc.get("loop", plan.loop))
        plan.fps, plan.priority = int(doc.get("fps", plan.fps)), doc.get("priority", plan.priority)
        from .bridge import performance

        was = performance(rig, old.sheet)[:2]
        adopt(doc, plan)
        now = performance(rig, solved()[1].sheet)[:2]
        return reply(look, CH.report(was, now) + "\n", (old, old_bake))

    # ------------------------------------------------------------------ look
    @session_tool()
    def look(
        what: str = "keys",
        view: str = "",
        frames: Optional[list[int]] = None,
        pose: str = "",
        beside: Optional[list[dict[str, Any]]] = None,
    ) -> Any:
        """See any session's clip. what:
        keys: its poses from two sides over the timing. action: frame by frame through the hit (or the pose named): does it read?
        arcs: the paths of hands, feet and weapon, a dot a frame. strip: evenly timed frames. pose: one pose all round, and its silhouette
        chart: the poses as written, to edit from (an older clip is translated, to make it again). numbers: where everything is, a row a frame
        hits: where each hit lands and which way it goes, as CFrames, for effects, hitboxes and knockback that match the animation
        viewer: a web page for the user, to turn, scrub and slow the clip down (give them the file). video: an mp4
        view: game (default), side, front, behind, top, low, left, back, game_right. frames: exactly these.
        beside: others in the shot, to pose a hit and its victim together: [{"session_id", "at": [right, forward], "face": 180, "start": frame}]
        (in a viewer: more clips on the page)."""
        what = (what or "keys").strip().lower()
        if view and view not in D.VIEWS:
            raise ValueError(f"view is one of {', '.join(D.VIEWS)}")
        if what == "chart" and S.require_plan().sheet:
            return Plain(ED.compact({k: v for k, v in document().items() if k != "priority"}))
        plan, prog, bake, rig = solved()
        if what == "chart":
            from .translate import chart

            return Plain("made with the older tools; this is what its poses come to, to make it again with animate. Keep its idea, not its numbers: use words, "
                         "push the poses, and give it better timing.\n" + ED.compact(chart(rig, prog, bake, plan.name)))
        if what == "numbers":
            if not plan.sheet:
                raise ValueError("sample_motion (more_tools) shows this clip's numbers; it was not made with animate")
            from .bridge import performance

            sheet, perf, _ = performance(rig, prog.sheet)
            return Plain(N.table(sheet, perf, window=(min(frames), max(frames)) if frames else None))
        if what == "hits":
            return Plain(ST.text(rig, prog, bake, item_of(plan, rig)))
        cast = []
        for b in beside or []:
            if not isinstance(b, dict) or "session_id" not in b:
                raise ValueError("beside is a list of {\"session_id\", \"at\": [right, forward], \"face\": degrees, \"start\": frame}")
            cast.append((b, other(b["session_id"])))
        if what == "viewer":
            from . import viewer as V

            clips = [(S.plan, S.lib, prog, bake)] + [(o.plan, o.lib, *o.ensure_solved()) for _, o in cast]
            moves = []
            for p, lib, pr, bk in clips:
                r = lib.rig(p.rig)
                moves.append(dict(name=p.name, say="", takes=[V.take(r, pr, bk, chart=chart_of(p, pr, r), item=item_of(p, r))]))
            return Plain(f"page for the user (open it in a browser, drag to turn): {V.save(moves, preview_path(plan, 'viewer.html'), plan.name)}")
        from . import pictures as P

        others = []
        for b, o in cast:
            oprog, obake = o.ensure_solved()
            at = b.get("at", [0, 3])
            others.append((P.Stage(o.lib.rig(o.plan.rig), oprog, obake, tint=(150, 150, 160), offset=(float(at[0]), 0.0, -float(at[1])),
                                   turned=float(b.get("face", 180))), int(b.get("start", 0))))
        views = [view] if view else None
        if what == "video":
            if not D.available():
                raise ValueError("numpy is not installed here, so there is no video")
            made = P.video(rig, prog, bake, preview_path(plan, "film.mp4"), views=tuple(views or ("game", "side")), item=item_of(plan, rig), others=others,
                           repeat=3 if plan.loop else 1)
            return Plain(f"film for the user: {made['file']} ({made['fps']:g} fps)")
        images = pictures(what, views, frames, pose, others)
        return [*images, Plain(words_about(3) if what == "keys" else f"{plan.name}: {what}")]

    # ------------------------------------------------------------------ vary
    @session_tool()
    def vary(ways: Optional[list[str]] = None, count: int = 4, seed: int = 0) -> Any:
        """Other takes on a clip, side by side, each its own session to carry on with: the quickest way past a first idea, and something for the
        user to choose from. ways: sharper, heavier, bigger, smoother, colder, mirrored, other opening, other ending, stepped, wilder (default: a mix)."""
        doc = document()
        plan, prog, bake, rig = solved()
        picks = [str(w).strip().lower() for w in ways or []]
        if not picks:
            import random

            pool = ["sharper", "other opening", "bigger", "heavier", "other ending", "wilder", "colder", "smoother"]
            random.Random(f"{plan.name}{seed}").shuffle(pool)
            picks = pool[: max(1, min(6, count))]
        clips = [(f"{plan.name}\nas it is\n{bake.frames} frames", rig, prog, bake)]
        lines = []
        for k, way in enumerate(picks[:6]):
            d = ED.variation(doc, way, seed + k)
            label = d.pop("_label", way)
            p = copy.deepcopy(plan)
            p.name = safe_name(f"{plan.name}_{way.replace(' ', '_')}")
            p.sheet = {a: b for a, b in d.items() if a not in ON_PLAN and b not in (None, [], "", {})}
            vprog = compile_plan(p, S.lib)
            from .bridge import bake as perform

            vbake = perform(rig, vprog)
            ident = save_copy(p)
            clips.append((f"{way}\n{ident[:8]}\n{vbake.frames} frames", rig, vprog, vbake))
            lines.append(f"  {ident[:8]}  {label}: {vbake.frames} frames")
        text = "takes (carry on with one by passing its session_id):\n" + "\n".join(lines)
        if not D.available():
            return Plain(text)
        from . import pictures as P

        path = preview_path(plan, "takes.png")
        P.rows(clips, path, item=item_of(plan, rig))
        return [Image(path=path), Plain(text)]

    def save_copy(plan) -> str:
        """This session with another clip, saved as a new session."""
        data = S.record()
        ident = uuid.uuid4().hex
        data.update(session_id=ident, storage_generation=0, revision=1, plan=plan.to_dict(), program=None, bake=None, last_critique=None, ledger={},
                    restored_revision=None, shown_critique=None, compose_warnings=[], visual_review={"status": "not_reviewed"},
                    runtime_review={"status": "not_reviewed"})
        atomic_json(state_dir() / ident / "r1.json", data)
        atomic_json(state_dir() / (ident + ".json"), data)
        return ident

    # ------------------------------------------------------------------ react
    @session_tool()
    def react(end: str = "auto", start: str = "idle", gap: Optional[float] = None, name: str = "") -> Any:
        """Make the victim's animation for the attack in this session, as a session of its own: it freezes on the same frames, is thrown the way
        each hit travels, folds or snaps by where it lands, and ends as end says: auto, down (flat on the floor), launch (up in the air, for a
        follow-up), stagger, slide, kneel, stand. start: idle, guard or block. gap: studs between the two (default: where the first hit reaches).
        Returns both together. The victim is a pose chart: change it with edit. Play both clips from the same moment."""
        plan, prog, bake, rig = solved()
        if not plan.sheet:
            raise ValueError("react reads a clip made with animate")
        from .bridge import performance

        sheet, perf, puppet = performance(rig, prog.sheet)
        doc, ahead, across = RE.victim(sheet, perf, puppet, end, start, gap)
        p = Plan(name=safe_name(name or f"{plan.name}_Victim"), rig=plan.rig, fps=plan.fps, priority=plan.priority)
        p.sheet = {a: b for a, b in doc.items() if b not in (None, [], "", {})}
        from .bridge import bake as play

        play(rig, compile_plan(p, S.lib))  # it plays, or nothing is saved
        ident = save_copy(p)
        mate = other(ident)
        mprog, mbake = mate.ensure_solved()
        text = (f"victim: session {ident[:8]} ('{p.name}', {mbake.frames} frames). It stands {ahead:.1f} studs ahead of the attacker"
                + (f" and {across:.1f} to its right" if abs(across) > 0.05 else "") + f", facing it: look(beside=[{{\"session_id\": \"{ident[:8]}\", "
                f"\"at\": [{across:.1f}, {ahead:.1f}], \"face\": 180}}]) shows both again.\n" + "\n".join(
                    f"  f{q.arrive:<4}{q.id}" for q in performance(mate.lib.rig(p.rig), mprog.sheet)[0].poses))
        if not D.available():
            return Plain(text)
        from . import pictures as P

        others = [(P.Stage(mate.lib.rig(p.rig), mprog, mbake, tint=(150, 150, 160), offset=(across, 0.0, -ahead), turned=180.0), 0)]
        path = preview_path(plan, "duet.png")
        hits = [b["frame"] for b in RE.blows(sheet, perf)]
        shown = sorted({max(0, hits[0] - 6), *hits[:4], *(min(bake.frames - 1, h) for h in (hits[-1] + 8, hits[-1] + 20, hits[-1] + 34))})
        P.keys(rig, prog, bake, path, views=("side", "game_right"), frames=shown, item=item_of(plan, rig), others=others, panel=(260, 220))
        return [Image(path=path), Plain(text)]

    # ------------------------------------------------------------------ words, ideas, taste
    @mcp.tool()
    def vocabulary(part: str = "") -> str:
        """Every word poses are written in. part: arms, legs, body, head, moves, styles, effects, or poses (saved ones); empty for all."""
        part = part.strip().lower()
        moves = "moves (how a pose is reached; frames it takes unless 'in' says):\n" + "\n".join(f"  {k:8} {v['frames']:>3}f  {v['say']}" for k, v in SH.MOVES.items())
        styles = "styles:\n" + "\n".join(f"  {k:13} {v['say']}" for k, v in SH.STYLES.items()) \
                 + "\n  change any: {\"base\": \"anime\", " + ", ".join(f'"{k}"' for k in sorted(SH.STYLE_KEYS - {"machine", "twitch"})) + "}"
        saved = ID.house()["poses"]
        kept = "saved poses (use with like):\n" + ("\n".join(f"  {k}: {json.dumps(v)}" for k, v in saved.items()) or "  none yet; house_style saves them")
        if part in ("move", "moves"):
            return moves
        if part in ("style", "styles"):
            return styles
        if part in ("fx", "effect", "effects"):
            return FX.listing()
        if part in ("pose", "poses", "saved"):
            return kept
        if part:
            return W.listing(part)
        return "\n".join([W.listing(), moves, styles, FX.listing(), *([kept] if saved else [])])

    @mcp.tool()
    def ideas(concept: str, count: int = 3, rig: str = "r6_classic") -> str:
        """Before animating: unlike ways to stage a move (how it opens, where its power comes from, its rhythm, how it ends), each as a pose chart that
        already plays, plus the user's taste. Call it so a clip does not come out like the last one. concept: the move in a few words."""
        from ..library import Library
        from .model import puppet_for

        try:
            puppet = puppet_for(Library().rig(rig))
        except (KeyError, ValueError, OSError):
            puppet = puppet_for(Library().rig("r6_classic"))
        recent = [o for _, d in recent_clips(5) if (o := ID.opening_of(d))]
        dealt = ID.deal(concept, max(1, min(5, count)), puppet=puppet)
        return ID.text(concept, dealt, ID.taste(), list(dict.fromkeys(recent)))

    @mcp.tool()
    def house_style(add: str = "", remove: str = "", save_pose: Optional[dict[str, Any]] = None) -> str:
        """The user's taste in animation and their characters' signature poses, remembered between sessions and shared by every AI that uses this
        server. Call with nothing to read it. add: one short rule, when the user says what they like or dislike in general. remove: the rule (or saved
        pose) containing this. save_pose: {"name": "gojo_stance", "body": ..., "arms": ..., "legs": ...}, then {"like": "gojo_stance"} in any clip."""
        data = ID.house()
        notes, kept = data["notes"], data["poses"]
        changed = False
        if add.strip():
            rule = " ".join(add.split())
            if len(rule) > 240:
                raise ValueError("one short rule at a time (under 240 characters)")
            notes = [n for n in notes if n.lower() != rule.lower()] + [rule]
            changed = True
        if save_pose:
            pose = {SH.SYNONYMS.get(str(k), str(k)): v for k, v in save_pose.items()}
            ident = re.sub(r"\W+", "_", str(pose.pop("id", "")).strip().lower()).strip("_")
            pose = {k: v for k, v in pose.items() if k in ED.CARRIED and k not in ("go", "face", "flip", "roll")}
            if not ident or not pose:
                raise ValueError("save_pose is {\"name\": ..., and any of body, head, arms, r_arm, l_arm, legs, r_leg, l_leg}")
            from ..library import Library
            from .model import puppet_for

            SH.read(dict(poses=[dict(id="pose", **pose)]), puppet_for(Library().rig("r6_classic")))  # it must be one that plays
            kept = {**kept, ident: pose}
            changed = True
        if remove.strip():
            low = remove.strip().lower()
            fewer = [n for n in notes if low not in n.lower()]
            left = {k: v for k, v in kept.items() if low != k}
            if len(fewer) == len(notes) and len(left) == len(kept):
                raise ValueError(f"no rule contains {remove!r} and no saved pose is called that")
            notes, kept, changed = fewer, left, True
        if changed:
            ID.set_house(dict(notes=notes, poses=kept))
        lines = ["house style:", *[f"  - {n}" for n in notes]] if notes else ["no house style yet"]
        if kept:
            lines.append("saved poses: " + ", ".join(kept))
        return "\n".join(lines)

    return dict(animate=animate, edit=edit, look=look, vary=vary, react=react, notes=words_about, pictures=pictures)
