"""
 @file
 @brief The Color Grade effect's colour math in Python, for small previews (the filter cards)

 This mirrors libopenshot's ColorGrade::grade_point step for step (linear light, white balance, exposure in stops,
 log contrast around middle grey, soft shadow/highlight masks, saturation and vibrance, a soft highlight shoulder,
 then offset/lift/gain/gamma wheels) so a card looks like what the video will look like. Keep the two in step.
"""

import math

MID_GREY = 0.18


def _srgb_to_linear(v):
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(v):
    if v <= 0.0:
        return 0.0
    return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1.0 / 2.4) - 0.055


def _smoothstep(edge0, edge1, x):
    t = min(1.0, max(0.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def _luminance(r, g, b):
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def wheel_bias(colour_rgb, amount, luma=0.0):
    """A wheel's per-channel push: colour_rgb is (r, g, b) in 0..1."""
    avg = sum(colour_rgb) / 3.0
    amount *= 1.5
    luma *= 0.5
    return tuple((c - avg) * amount + luma for c in colour_rgb)


def grade(rgb, controls, wheels=None):
    """Grade one display RGB triple (0..1). controls: temperature, tint, exposure, contrast, highlights, shadows,
    saturation, vibrance. wheels: {"global"|"shadows"|"midtones"|"highlights": (dr, dg, db)} from wheel_bias()."""
    temperature = controls.get("temperature", 0.0)
    tint = controls.get("tint", 0.0)
    exposure = controls.get("exposure", 0.0)
    contrast = controls.get("contrast", 0.0)
    shadows = controls.get("shadows", 0.0)
    highlights = controls.get("highlights", 0.0)
    saturation = controls.get("saturation", 1.0)
    vibrance = controls.get("vibrance", 0.0)
    r, g, b = (_srgb_to_linear(c) for c in rgb)

    gr = math.exp(1.2 * temperature + 0.3 * tint)
    gg = math.exp(0.15 * temperature - 0.8 * tint)
    gb = math.exp(-1.6 * temperature + 0.3 * tint)
    norm = 1.0 / _luminance(gr, gg, gb)
    gain = 2.0 ** exposure
    r, g, b = r * gr * norm * gain, g * gg * norm * gain, b * gb * norm * gain

    if contrast:
        slope = max(0.15, 1.0 + contrast)
        r, g, b = (MID_GREY * (c / MID_GREY) ** slope if c > 0 else c for c in (r, g, b))

    if shadows or highlights:
        stops = math.log2(max(1e-6, _luminance(r, g, b)) / MID_GREY)
        tone = 2.0 ** (2.0 * (shadows * (1.0 - _smoothstep(-5.0, 0.5, stops)) + highlights * _smoothstep(-0.5, 2.5, stops)))
        r, g, b = r * tone, g * tone, b * tone

    y = _luminance(r, g, b)
    hi, lo = max(r, g, b), min(r, g, b)
    chroma = (hi - lo) / hi if hi > 1e-6 else 0.0
    sat = max(0.0, saturation * (1.0 + vibrance * (1.0 - chroma) ** 2))
    r, g, b = (y + (c - y) * sat for c in (r, g, b))

    r, g, b = (_linear_to_srgb(max(0.0, c)) for c in (r, g, b))
    hi = max(r, g, b)
    if hi > 0.86:
        rolled = 0.86 + 0.14 * math.tanh((hi - 0.86) / 0.14)
        r, g, b = r * rolled / hi, g * rolled / hi, b * rolled / hi

    if wheels:
        zero = (0.0, 0.0, 0.0)
        offset, lift = wheels.get("global", zero), wheels.get("shadows", zero)
        gamma, gain_w = wheels.get("midtones", zero), wheels.get("highlights", zero)
        out = []
        for i, v in enumerate((r, g, b)):
            v += offset[i]
            v = v + lift[i] * (1.0 - v)
            v *= max(0.0, 1.0 + 1.5 * gain_w[i])
            if gamma[i] and v > 0:
                v = v ** (1.0 / max(0.2, 1.0 + 2.0 * gamma[i]))
            out.append(v)
        r, g, b = out
    return tuple(min(1.0, max(0.0, c)) for c in (r, g, b))
