"""How a line travels when the song moves on to the next one.

Lifted out of `overlay`, where it was tangled up with CoreAnimation. What
is here is the argument about *shape* — how fast, how far past the mark,
whether it winds back first — expressed as numbers. What each system does
with those numbers is different in kind, not in degree:

    macOS    hands the spring to CASpringAnimation, which integrates it in
             the window server, off our process entirely
    Windows  integrates it here, one step per frame, and moves the rows

Both read the same nine presets and the same two sliders, so a curve saved
on one machine describes the same movement on the other.
"""

import math

SPRING_MASS = 1.0
SAVED_PREFIX = "saved:"
DIP_FRAMES = 10

# How the two apps we are matching move their lyrics. Apple Music rides a
# SwiftUI spring; YouTube Music uses Material's "emphasized" curve, which
# never overshoots but coasts to a long stop.
MOTION_PRESETS = {
    # Pulled further apart than the stock values: at 0.86 damping and a
    # 0.45s ease the two were near-indistinguishable side by side.
    "apple": {"kind": "spring", "response": 0.42, "damping": 0.72},
    "youtube": {"kind": "ease", "duration": 0.68, "control": (0.05, 0.7, 0.1, 1.0)},
    # Sails past the mark and drops back onto it — a loose spring, so the
    # overshoot lands above the target rather than dipping below first.
    "overshoot": {"kind": "spring", "response": 0.45, "damping": 0.55},
    # Winds back before it rises — no shipping app does this, but it reads
    # as deliberate anticipation rather than a plain slide.
    "dip": {
        "kind": "dip", "response": 0.50, "damping": 0.97,
        "dip": 4.0, "wind": 0.13,
    },
    # The four above vary mostly in how much they overshoot. These vary in
    # the other directions — how fast, and whether a spring is involved at
    # all — so the list reads as a set of choices instead of one idea at
    # four settings.
    #
    # Quick and done. Nothing to watch; the line is simply there.
    "snap": {"kind": "spring", "response": 0.20, "damping": 1.0},
    # Slow and heavy, arriving rather than moving. For a quiet desk.
    "drift": {"kind": "spring", "response": 0.95, "damping": 1.0},
    # Several visible swings before it settles. Loose on purpose.
    "bounce": {"kind": "spring", "response": 0.55, "damping": 0.30},
    # No spring anywhere: one even curve in, one out. Mechanical, calm,
    # and the only one here that never passes its mark.
    "glide": {"kind": "ease", "duration": 0.52, "control": (0.4, 0.0, 0.2, 1.0)},
    # Holds still a beat, then goes — the pause is the whole effect.
    "hold": {"kind": "ease", "duration": 0.62, "control": (0.9, 0.0, 0.15, 1.0)},
}

# The opacity curve the rows cross-fade on, shared so both systems fade at
# the same rate as they move.
FADE_CONTROL = (0.32, 0.72, 0.0, 1.0)

_duration_cache = {}


def spec():
    """Motion parameters for the chosen reference or saved signature."""
    from .config import config

    preset = config.get("motion_preset")
    if preset in MOTION_PRESETS:
        return MOTION_PRESETS[preset]

    if preset.startswith(SAVED_PREFIX):
        name = preset[len(SAVED_PREFIX):]
        for saved in config.get("saved_motions"):
            if saved.get("name") == name:
                return {
                    "kind": "spring",
                    "response": float(saved["response"]),
                    "damping": float(saved["damping"]),
                }

    return {
        "kind": "spring",
        "response": float(config.get("motion_response")),
        "damping": float(config.get("motion_damping")),
    }


def spring_constants(spec_):
    """Stiffness and damping, converted the way SwiftUI converts them.

    A response/dampingFraction pair is the vocabulary the settings window
    speaks, because it is the one where both dials mean something you can
    hear. This is the arithmetic that turns it into a physical spring.
    """
    response = max(float(spec_["response"]), 0.05)
    stiffness = (2.0 * math.pi / response) ** 2 * SPRING_MASS
    damping = 4.0 * math.pi * float(spec_["damping"]) * SPRING_MASS / response
    return stiffness, damping


def settling_duration(spec_):
    """Roughly how long a spring takes to stop mattering.

    CASpringAnimation answers this itself on macOS, and the number below is
    fitted to what it answers — checked against `settlingDuration` across
    the preset table so the two systems agree on how long a transition
    lasts. Windows has nothing to ask, and a curve that never formally ends
    still has to stop being drawn.
    """
    stiffness, damping = spring_constants(spec_)
    omega = math.sqrt(stiffness / SPRING_MASS)
    zeta = damping / (2.0 * math.sqrt(stiffness * SPRING_MASS))
    if zeta >= 1.0:
        # Critically or over-damped: no oscillation, so it is the slow root
        # of the characteristic equation that decides when it is over.
        rate = omega * (zeta - math.sqrt(max(zeta * zeta - 1.0, 0.0)))
    else:
        rate = omega * zeta
    if rate <= 1e-6:
        return 2.0
    # Four time constants puts the remaining travel under 2%, which is
    # under a point at the distances a lyric row moves.
    return min(4.0 / rate, 4.0)


def duration(spec_=None):
    """How long one transition runs, for the animations that need telling."""
    spec_ = spec_ or spec()
    key = tuple(sorted((k, tuple(v) if isinstance(v, tuple) else v)
                       for k, v in spec_.items()))
    if _duration_cache.get("key") != key:
        _duration_cache["key"] = key
        if spec_["kind"] == "ease":
            total = float(spec_["duration"])
        else:
            total = settling_duration(spec_)
            if spec_["kind"] == "dip":
                total += float(spec_["wind"])
        _duration_cache["value"] = total
    return _duration_cache["value"]


def bezier(control, t):
    """y at time t on a CSS/CoreAnimation cubic-bezier curve.

    Both control points are given as (x1, y1, x2, y2) with the ends pinned
    at (0,0) and (1,1) — the same four numbers CAMediaTimingFunction takes,
    so a preset reads identically on both systems. Solved by bisection on
    x: cheap enough at these rates, and it cannot diverge the way
    Newton-Raphson does near a flat control point, which is exactly the
    shape "hold" has.
    """
    x1, y1, x2, y2 = control
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0

    def cubic(a, b, u):
        v = 1.0 - u
        return 3 * v * v * u * a + 3 * v * u * u * b + u * u * u

    low, high = 0.0, 1.0
    for _ in range(28):
        mid = (low + high) / 2
        if cubic(x1, x2, mid) < t:
            low = mid
        else:
            high = mid
    return cubic(y1, y2, (low + high) / 2)


def path(step, spec_=None, fps=60.0):
    """The whole travel of one row, sampled — offsets from its resting place.

    Returns a list of positions starting at `-step` (where the row was a
    moment ago) and ending at 0.0 (where it belongs), one entry per frame.
    macOS never calls this: it hands the same spec to CoreAnimation and the
    window server does the integrating. Windows walks the list.
    """
    spec_ = spec_ or spec()
    total = duration(spec_)
    frames = max(int(round(total * fps)), 2)

    if spec_["kind"] == "ease":
        control = spec_["control"]
        return [
            -step * (1.0 - bezier(control, i / frames))
            for i in range(frames + 1)
        ]

    if spec_["kind"] == "dip":
        return _dip_path(step, spec_, fps)

    stiffness, damping = spring_constants(spec_)
    return _integrate(-step, 0.0, stiffness, damping, total, fps)


def _integrate(position, velocity, stiffness, damping, seconds, fps):
    """Semi-implicit Euler at a fixed small step, resampled to the frame rate.

    Integrated at 240Hz regardless of what the display runs at: a stiff
    preset ("snap" is 987 N/m) is not stable at 60Hz, and the row visibly
    rang instead of settling. Sampling the fine simulation down to frames
    costs nothing and makes the motion identical on a 60Hz panel and a
    120Hz one.
    """
    dt = 1.0 / 240.0
    per_frame = max(int(round(240.0 / fps)), 1)
    steps = max(int(seconds * 240.0), per_frame)
    out = [position]
    for i in range(steps):
        accel = (-stiffness * position - damping * velocity) / SPRING_MASS
        velocity += accel * dt
        position += velocity * dt
        if (i + 1) % per_frame == 0:
            out.append(position)
    out.append(0.0)
    return out


def _dip_path(step, spec_, fps):
    """Wind down a little, then release upward and settle.

    A spring cannot wind backwards on its own — the restoring force swamps
    any starting velocity — so the dip is drawn explicitly and the spring
    is integrated from the bottom of it.
    """
    stiffness, damping = spring_constants(spec_)
    dip = float(spec_["dip"])
    wind = float(spec_["wind"]) if dip > 0.01 else 0.0
    settle = max(duration(spec_) - wind, 0.05)

    values = []
    wind_frames = max(int(round(wind * fps)), 1) if wind > 0 else 0
    for i in range(wind_frames + 1):
        u = i / max(wind_frames, 1)
        # Slowest at the very start, so it leaves rest gently.
        values.append(-step - dip * (u * u * (3.0 - 2.0 * u)))

    values.extend(
        _integrate(-step - dip, 0.0, stiffness, damping, settle, fps)[1:]
    )
    return values


def fade(t):
    """Where an opacity cross-fade has got to at fraction `t` of its run."""
    return bezier(FADE_CONTROL, max(0.0, min(t, 1.0)))
