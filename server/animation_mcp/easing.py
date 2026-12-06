"""Easing functions shared by the compiler, the fallback engine, and the
Blender daemon (which also maps names onto native F-curve easings).

An easing maps normalized time t in [0,1] to progress in [0,1] (back/elastic
may overshoot 1.0 - that is the point: anime snap and settle for free).
"""
from __future__ import annotations

import math
from typing import Callable

EaseFn = Callable[[float], float]


def linear(t: float) -> float:
    return t


def sine_in(t: float) -> float:
    return 1.0 - math.cos(t * math.pi / 2.0)


def sine_out(t: float) -> float:
    return math.sin(t * math.pi / 2.0)


def sine_in_out(t: float) -> float:
    return -(math.cos(math.pi * t) - 1.0) / 2.0


def quad_in(t: float) -> float:
    return t * t


def quad_out(t: float) -> float:
    return 1.0 - (1.0 - t) ** 2


def cubic_in(t: float) -> float:
    return t ** 3


def cubic_out(t: float) -> float:
    return 1.0 - (1.0 - t) ** 3


def cubic_in_out(t: float) -> float:
    return 4 * t ** 3 if t < 0.5 else 1.0 - ((-2 * t + 2) ** 3) / 2.0


def quart_out(t: float) -> float:
    return 1.0 - (1.0 - t) ** 4


def expo_in(t: float) -> float:
    return 0.0 if t <= 0.0 else 2.0 ** (10.0 * t - 10.0)


def expo_out(t: float) -> float:
    return 1.0 if t >= 1.0 else 1.0 - 2.0 ** (-10.0 * t)


def back_out(t: float, overshoot: float = 0.35) -> float:
    # classic "back" with tunable overshoot (s ~ 1.70158 gives 10% overshoot)
    s = 1.70158 * (overshoot / 0.10) if overshoot > 0 else 0.0
    u = t - 1.0
    return 1.0 + (s + 1.0) * u ** 3 + s * u ** 2


def back_in(t: float, overshoot: float = 0.35) -> float:
    s = 1.70158 * (overshoot / 0.10) if overshoot > 0 else 0.0
    return (s + 1.0) * t ** 3 - s * t ** 2


def constant(t: float) -> float:
    # A held drawing: the previous value until the key's own frame, then a jump.
    return 1.0 if t >= 1.0 else 0.0


def elastic_out(t: float) -> float:
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    c4 = (2.0 * math.pi) / 3.0
    return 2.0 ** (-10.0 * t) * math.sin((t * 10.0 - 0.75) * c4) + 1.0


_TABLE: dict[str, EaseFn] = {
    "spline": linear,  # contextual interpolation supplied by curves.Curve
    "linear": linear,
    "sine_in": sine_in,
    "sine_out": sine_out,
    "sine_in_out": sine_in_out,
    "quad_in": quad_in,
    "quad_out": quad_out,
    "cubic_in": cubic_in,
    "cubic_out": cubic_out,
    "cubic_in_out": cubic_in_out,
    "quart_out": quart_out,
    "expo_in": expo_in,
    "expo_out": expo_out,
    "back_out": back_out,
    "back_in": back_in,
    "elastic_out": elastic_out,
    "constant": constant,
    # strike easing: nearly all the motion happens in the last 30% of the
    # segment - reads as "snap". expo_in is the workhorse of punchy combat.
    "snap": expo_in,
}


def get(name: str, overshoot: float = 0.35) -> EaseFn:
    name = (name or "linear").lower()
    fn = _TABLE.get(name, linear)
    if name in ("back_out", "back_in"):
        return lambda t: fn(t, overshoot)  # type: ignore[call-arg]
    return fn


def names() -> list[str]:
    return sorted(_TABLE.keys())


# Mapping to Blender F-curve (interpolation, easing) pairs so the Blender
# engine can use native curves instead of densely sampled keys.
BLENDER_MAP: dict[str, tuple[str, str]] = {
    "linear": ("LINEAR", "EASE_IN_OUT"),
    "sine_in": ("SINE", "EASE_IN"),
    "sine_out": ("SINE", "EASE_OUT"),
    "sine_in_out": ("SINE", "EASE_IN_OUT"),
    "quad_in": ("QUAD", "EASE_IN"),
    "quad_out": ("QUAD", "EASE_OUT"),
    "cubic_in": ("CUBIC", "EASE_IN"),
    "cubic_out": ("CUBIC", "EASE_OUT"),
    "cubic_in_out": ("CUBIC", "EASE_IN_OUT"),
    "quart_out": ("QUART", "EASE_OUT"),
    "expo_in": ("EXPO", "EASE_IN"),
    "expo_out": ("EXPO", "EASE_OUT"),
    "back_out": ("BACK", "EASE_OUT"),
    "back_in": ("BACK", "EASE_IN"),
    "elastic_out": ("ELASTIC", "EASE_OUT"),
    "snap": ("EXPO", "EASE_IN"),
    "constant": ("CONSTANT", "EASE_IN_OUT"),
}
