"""GIF's centisecond timing needs an explicit sampling schedule.

Avoid sub-20ms delays: several viewers clamp them to 100ms. MP4 remains the
preferred evidence format for exact frame cadence and real-time review.
"""
import math


def gif_schedule(frames, fps, every_n=0, loop=False):
    if type(frames) is not int or frames < 1 or not math.isfinite(fps) or fps <= 0:
        raise ValueError('Positive frame count and FPS required')
    if type(every_n) is not int or every_n < 0:
        raise ValueError('every_n must be a nonnegative integer')
    end = frames-1
    step = max(every_n or 1, math.ceil(fps/50))
    samples = list(range(0, max(end, 1), step))
    # Merge the short remainder into its preceding sample.
    if len(samples) > 1 and (end-samples[-1])/fps < .02-1e-10:
        samples.pop()
    boundaries = [f/fps for f in samples] + [end/fps]
    durations = [max(20, (round(b*100)-round(a*100))*10)
                 for a,b in zip(boundaries,boundaries[1:])]
    if not loop and end:
        samples.append(end)
        durations.append(20)  # Display the endpoint; this is an explicit terminal hold.
    return dict(sample_frames=samples, durations_ms=durations,
                source_duration_seconds=end/fps, encoded_duration_seconds=sum(durations)/1000,
                loop=bool(loop), terminal_hold_ms=20 if not loop and end else 0,
                note='Centisecond GIF timing with delays of at least 20ms. Use MP4 for exact cadence.')
