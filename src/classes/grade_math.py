"""
 @file
 @brief The Color Grade effect's colour math in Python, for small previews (the filter cards)

 This mirrors libopenshot's ColorGrade::grade_point step for step: linear light, Bradford white balance (temperature
 along the daylight locus in mireds, tint across it), exposure in stops, contrast / shadows / highlights on
 brightness only, saturation and vibrance in display encoding, offset/lift/gamma/gain wheels, and a gamut fit that
 blends toward grey instead of clipping channels. Keep the two in step.
"""

import math

MID_GREY = 0.18

_RGB_TO_XYZ = ((0.4124564, 0.3575761, 0.1804375), (0.2126729, 0.7151522, 0.0721750), (0.0193339, 0.1191920, 0.9503041))
_XYZ_TO_RGB = ((3.2404542, -1.5371385, -0.4985314), (-0.9692660, 1.8760108, 0.0415560), (0.0556434, -0.2040259, 1.0572252))
_BRADFORD = ((0.8951, 0.2664, -0.1614), (-0.7502, 1.7135, 0.0367), (0.0389, -0.0685, 1.0296))
_BRADFORD_INV = ((0.9869929, -0.1470543, 0.1599627), (0.4323053, 0.5183603, 0.0492912), (-0.0085287, 0.0400428, 0.9684867))


def _srgb_to_linear(v):
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(v):
    a = abs(v)
    e = a * 12.92 if a <= 0.0031308 else 1.055 * a ** (1.0 / 2.4) - 0.055
    return -e if v < 0 else e


def _smoothstep(edge0, edge1, x):
    t = min(1.0, max(0.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def _luminance(r, g, b):
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _mul(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))


def _locus_uv(T):
    T = max(1700.0, min(24000.0, T))
    t1 = 1.0 / T
    t2, t3 = t1 * t1, t1 * t1 * t1
    if T <= 4000.0:
        x = -0.2661239e9 * t3 - 0.2343589e6 * t2 + 0.8776956e3 * t1 + 0.179910
    else:
        x = -3.0258469e9 * t3 + 2.1070379e6 * t2 + 0.2226347e3 * t1 + 0.240390
    if T <= 2222.0:
        y = -1.1063814 * x ** 3 - 1.34811020 * x * x + 2.18555832 * x - 0.20219683
    elif T <= 4000.0:
        y = -0.9549476 * x ** 3 - 1.37418593 * x * x + 2.09137015 * x - 0.16748867
    else:
        y = 3.0817580 * x ** 3 - 5.87338670 * x * x + 3.75112997 * x - 0.37001483
    d = -2.0 * x + 12.0 * y + 3.0
    return 4.0 * x / d, 6.0 * y / d


def white_balance_matrix(temperature, tint):
    """Linear-RGB matrix for temperature (-1 cool .. +1 warm) and tint (-1 green .. +1 magenta)."""
    mired = 1.0e6 / 6504.0 - temperature * 70.0
    T = 1.0e6 / mired
    u, v = _locus_uv(T)
    u2, v2 = _locus_uv(T * 1.02)
    nu, nv = -(v2 - v), u2 - u
    length = math.hypot(nu, nv)
    nu, nv = nu / length, nv / length
    if nv < 0:
        nu, nv = -nu, -nv
    # D65 sits a hair above the Planckian locus; start from it so 0 / 0 is exactly neutral (as in the C++ effect)
    dx, dy = 0.3127, 0.3290
    bu, bv = _locus_uv(6504.0)
    u += 4.0 * dx / (-2.0 * dx + 12.0 * dy + 3.0) - bu
    v += 6.0 * dy / (-2.0 * dx + 12.0 * dy + 3.0) - bv
    u += nu * tint * 0.02
    v += nv * tint * 0.02
    den = 2.0 * u - 8.0 * v + 4.0
    x, y = 3.0 * u / den, 2.0 * v / den
    src = (x / y, 1.0, (1.0 - x - y) / y)
    dst = (0.95047, 1.0, 1.08883)
    ls = [sum(_BRADFORD[i][j] * src[j] for j in range(3)) for i in range(3)]
    ld = [sum(_BRADFORD[i][j] * dst[j] for j in range(3)) for i in range(3)]
    scale = ((ld[0] / ls[0], 0, 0), (0, ld[1] / ls[1], 0), (0, 0, ld[2] / ls[2]))
    return _mul(_XYZ_TO_RGB, _mul(_BRADFORD_INV, _mul(scale, _mul(_BRADFORD, _RGB_TO_XYZ))))


def wheel_bias(colour_rgb, amount, luma=0.0):
    """A wheel's per-channel push: colour_rgb is (r, g, b) in 0..1. Zero-mean colour push plus brightness."""
    avg = sum(colour_rgb) / 3.0
    return tuple((c - avg) * amount + luma for c in colour_rgb)


def _split(w):
    mean = sum(w) / 3.0
    return mean, tuple(c - mean for c in w)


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

    if abs(temperature) > 1e-5 or abs(tint) > 1e-5:
        m = white_balance_matrix(temperature, tint)
        r, g, b = (m[i][0] * r + m[i][1] * g + m[i][2] * b for i in range(3))

    gain = 2.0 ** exposure
    r, g, b = r * gain, g * gain, b * gain

    if contrast or shadows or highlights:
        y = _luminance(r, g, b)
        if y > 1e-6:
            y2 = y
            if contrast:
                y2 = MID_GREY * (y2 / MID_GREY) ** max(0.15, 1.0 + contrast)
            if shadows or highlights:
                stops = math.log2(max(1e-6, y2) / MID_GREY)
                y2 *= 2.0 ** (2.0 * (shadows * (1.0 - _smoothstep(-5.0, 0.5, stops)) + highlights * _smoothstep(-0.5, 2.5, stops)))
            scale = min(64.0, y2 / y)
            r, g, b = r * scale, g * scale, b * scale

    r, g, b = (_linear_to_srgb(c) for c in (r, g, b))

    if saturation != 1.0 or vibrance:
        y = _luminance(r, g, b)
        hi, lo = max(r, g, b), min(r, g, b)
        chroma = min(1.0, max(0.0, (hi - lo) / hi)) if hi > 1e-6 else 0.0
        sat = max(0.0, saturation * (1.0 + vibrance * (1.0 - chroma) ** 2))
        r, g, b = (y + (c - y) * sat for c in (r, g, b))

    if wheels:
        zero = (0.0, 0.0, 0.0)
        off_l, off_d = _split(wheels.get("global", zero))
        lift_l, lift_d = _split(wheels.get("shadows", zero))
        gam_l, gam_d = _split(wheels.get("midtones", zero))
        gain_l, gain_d = _split(wheels.get("highlights", zero))
        out = []
        for i, v in enumerate((r, g, b)):
            v += 0.20 * (off_d[i] + off_l)
            v += 0.30 * (lift_d[i] + lift_l) * (1.0 - min(1.0, max(0.0, v)))
            v *= math.exp(0.8 * gain_d[i]) * max(0.0, 1.0 + 0.8 * gain_l)
            if v > 0 and (gam_d[i] or gam_l):
                v = v ** math.exp(-0.7 * (gam_d[i] + gam_l))
            out.append(v)
        r, g, b = out

    y = _luminance(r, g, b)
    lo = min(r, g, b)
    if lo < 0.0:
        if y <= 0.0:
            r = g = b = 0.0
        else:
            t = y / (y - lo)
            r, g, b = (y + (c - y) * t for c in (r, g, b))
    hi = max(r, g, b)
    if hi > 1.0:
        y = _luminance(r, g, b)
        if y >= 1.0:
            r = g = b = 1.0
        else:
            t = (1.0 - y) / (hi - y)
            r, g, b = (y + (c - y) * t for c in (r, g, b))
    return tuple(min(1.0, max(0.0, c)) for c in (r, g, b))


# ------------------------------------------------------------------ white balance from a picked pixel
def estimate_source(displayed, controls, wheels=None, steps=40):
    """The picture's own colour behind a pixel that is shown with `controls` already applied. grade() is not
    exactly invertible (clipping), so this walks toward the colour that grades to what is shown."""
    source = tuple(displayed)
    for _ in range(steps):
        now = grade(source, controls, wheels)
        error = [d - n for d, n in zip(displayed, now)]
        if max(abs(e) for e in error) < 1e-4:
            break
        source = tuple(min(1.0, max(0.0, s + 0.8 * e)) for s, e in zip(source, error))
    return source


def _wb_residual(linear, temperature, tint):
    m = white_balance_matrix(temperature, tint)
    out = [m[i][0] * linear[0] + m[i][1] * linear[1] + m[i][2] * linear[2] for i in range(3)]
    mean = max(1e-9, sum(out) / 3.0)
    return (out[0] - mean) / mean, (out[2] - mean) / mean


def solve_white_balance(source_rgb):
    """Temperature and tint (-1..1) that make this display colour (0..1) neutral grey, or None when the pixel is
    too dark or too bright to say anything about the light. The second value says the pixel was so coloured that
    the answer ran into the end of the sliders."""
    linear = [_srgb_to_linear(min(1.0, max(0.0, c))) for c in source_rgb]
    if max(linear) < 0.02 or min(linear) > 0.98 and max(linear) - min(linear) < 1e-4:
        return None
    t = n = 0.0
    h = 1e-3
    for _ in range(40):
        e0, e1 = _wb_residual(linear, t, n)
        if abs(e0) < 1e-6 and abs(e1) < 1e-6:
            break
        a0, a1 = _wb_residual(linear, t + h, n)
        b0, b1 = _wb_residual(linear, t, n + h)
        j00, j10, j01, j11 = (a0 - e0) / h, (a1 - e1) / h, (b0 - e0) / h, (b1 - e1) / h
        det = j00 * j11 - j01 * j10
        if abs(det) < 1e-12:
            break
        dt = -(j11 * e0 - j01 * e1) / det
        dn = -(-j10 * e0 + j00 * e1) / det
        t = min(1.0, max(-1.0, t + 0.8 * dt))
        n = min(1.0, max(-1.0, n + 0.8 * dn))
    e0, e1 = _wb_residual(linear, t, n)
    if abs(t) < 0.01 and abs(n) < 0.01:    # a grey needs nothing; the slider steps are 0.01 anyway
        t = n = 0.0
    return t, n, (abs(e0) > 0.02 or abs(e1) > 0.02)
