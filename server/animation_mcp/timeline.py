"""Carry gameplay events through operations that bake or retime character motion.

Event-only beats retain hit semantics without changing any pose channel. Baked
pause spans describe time already present in the samples; they never insert a
second pause into the animation. Marker multiplicity is intentional.
"""
from collections import defaultdict, deque
import copy

from .schemas import Beat, MarkerSpec


def carry_events(result, program, *, frame_map=None, prefix="event", source_range=None):
    frame_map = frame_map or (lambda frame: frame)
    by_id = {beat.id: beat for beat in result.beats}
    hits = defaultdict(deque)
    for hit in program.hits:
        hits[(hit["frame"], str(hit["index"]))].append(hit)
    for i, marker in enumerate(program.markers):
        if source_range is not None and not source_range[0] <= marker.frame <= source_range[1]:
            continue
        frame = int(frame_map(marker.frame))
        beat_id = f"f{frame}"
        if beat_id not in by_id:
            raise ValueError("Baked event frame is outside the destination samples")
        matches = hits[(marker.frame, str(marker.value or "1"))] if marker.name == "Hit" else None
        if matches:
            hit = matches.popleft()
            tags = list(program.beat_meta.get(hit.get("beat"), {}).get("tags", []))
            if not any(tag.startswith("effector:") for tag in tags):
                tags.append("effector:" + hit["effector"])
            # Two simultaneous strikes can use different effectors. A separate
            # empty beat prevents one event's tags from overwriting the other.
            if by_id[beat_id].tags and by_id[beat_id].tags != tags:
                beat_id = f"{prefix}_{i}"
                if beat_id in by_id:
                    raise ValueError("Use a unique event prefix for each source clip")
                beat = Beat(beat_id, t=frame/result.fps, dur=0, tags=tags)
                result.beats.append(beat)
                by_id[beat_id] = beat
            else:
                by_id[beat_id].tags = tags
        result.markers.append(MarkerSpec(beat_id, marker.name, marker.value))
    for a, b in program.pauses:
        if source_range is not None:
            a, b = max(a, source_range[0]), min(b, source_range[1])
            if b <= a:
                continue
        result.baked_hit_pauses.append(dict(start=frame_map(a)/result.fps, end=frame_map(b)/result.fps))
    result.beats.sort(key=lambda beat: beat.t)
    return result


def preserve_metadata(plan, **updates):
    result = copy.deepcopy(plan.metadata)
    result.update(updates)
    return result


def build_cue_timeline(program, provenance=None):
    """One ordered, lossless cue representation for standalone and MCP exports."""
    # Authored End markers can occur anywhere or have duplicate values. A private
    # transport marker identifies the real last frame without firing old effects
    # when AnimationTrack:Stop resets TimePosition before the next Heartbeat.
    end_name = "_AnimMCP_CueEnd"
    names = {m.name for m in program.markers}
    while end_name in names:
        end_name += "_"
    return dict(
        schema="animmcp-cues/1", **(provenance or {}), fps=program.fps,
        duration=(program.frames-1)/program.fps,
        cues=[dict(name=m.name, value=m.value, frame=m.frame, time=m.frame/program.fps)
              for m in program.markers],
        authority="cosmetic", reset_policy="rebuild_active_states_skip_pulses_on_seek_cleanup_on_cancel",
        end_marker=dict(name=end_name, value="animmcp-cues/1"),
    )
