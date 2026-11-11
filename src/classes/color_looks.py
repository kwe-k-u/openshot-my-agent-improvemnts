"""
 @file
 @brief Ready-made colour looks (the "Filters" of the Color tab) built on the Color Grade effect

 Each look is a set of Color Grade controls. preview() draws roughly what a look does to a picture, so the tab can
 show every look on the user's own footage before it is applied.
"""

from classes.color_presets import _set_curve, _set_scalar, _wheel_entry, neutral_grade

S_CURVE = [{"x": 0.0, "y": 0.0}, {"x": 0.25, "y": 0.20}, {"x": 0.75, "y": 0.82}, {"x": 1.0, "y": 1.0}]
CRUSH = [{"x": 0.0, "y": 0.0}, {"x": 0.2, "y": 0.12}, {"x": 0.8, "y": 0.88}, {"x": 1.0, "y": 1.0}]

# id: (name, controls, wheels {region: (colour, amount)}, curve points for the master curve)
LOOKS = {
    "auto": ("Auto", {"contrast": 0.18, "highlights": -0.08, "shadows": 0.08, "vibrance": 0.06}, {}, S_CURVE),
    "vivid": ("Vivid", {"contrast": 0.12, "saturation": 1.28, "vibrance": 0.25}, {}, None),
    "warm": ("Warm", {"temperature": 0.22, "tint": 0.04, "saturation": 1.05}, {}, None),
    "cool": ("Cool", {"temperature": -0.22, "tint": -0.03, "saturation": 1.03}, {}, None),
    "cinematic": ("Cinematic", {"contrast": 0.16, "saturation": 1.05, "shadows": 0.08},
                  {"shadows": ("#1f8a9c", 0.30), "highlights": ("#ff9a3c", 0.22)}, S_CURVE),
    "golden": ("Golden hour", {"temperature": 0.35, "tint": 0.05, "exposure": 0.1, "saturation": 1.1},
               {"highlights": ("#ffc36b", 0.22)}, None),
    "vintage": ("Vintage", {"temperature": 0.14, "saturation": 0.8, "contrast": -0.05},
                {"highlights": ("#ffd9a0", 0.16), "shadows": ("#3a4f6b", 0.12)},
                [{"x": 0.0, "y": 0.10}, {"x": 1.0, "y": 0.96}]),
    "matte": ("Matte", {"contrast": -0.1, "saturation": 0.9}, {}, [{"x": 0.0, "y": 0.14}, {"x": 1.0, "y": 0.97}]),
    "pastel": ("Pastel", {"exposure": 0.15, "contrast": -0.15, "saturation": 0.75}, {},
               [{"x": 0.0, "y": 0.08}, {"x": 1.0, "y": 1.0}]),
    "fresh": ("Fresh", {"exposure": 0.1, "saturation": 1.1, "temperature": -0.05, "tint": -0.03, "vibrance": 0.2}, {}, None),
    "moody": ("Moody", {"exposure": -0.15, "contrast": 0.2, "saturation": 0.8, "temperature": -0.1, "shadows": -0.1},
              {"shadows": ("#2a5a7a", 0.2)}, None),
    "dramatic": ("Dramatic", {"contrast": 0.3, "highlights": -0.2, "shadows": -0.1, "saturation": 1.1, "vibrance": 0.1},
                 {}, S_CURVE),
    "bw": ("Black & white", {"saturation": 0.0, "contrast": 0.1}, {}, None),
    "noir": ("Noir", {"saturation": 0.0, "contrast": 0.35, "exposure": -0.1}, {}, CRUSH),
}
ORDER = list(LOOKS)


def build(effect_json, look_id):
    """The Color Grade effect set to a look (keeps the effect's id and order)."""
    _name, controls, wheels, curve = LOOKS[look_id]
    payload = neutral_grade(effect_json)
    for key, value in controls.items():
        _set_scalar(payload, key, value)
    for region, (colour, amount) in wheels.items():
        payload["wheels"][region] = _wheel_entry(colour, amount, 0.0)
    if curve:
        _set_curve(payload, "curve_all", curve)
    return payload


def _clamp(value):
    return 0.0 if value < 0 else 1.0 if value > 1 else value


def _curve(points, value):
    """Straight-line interpolation through the curve points."""
    if not points:
        return value
    last = points[0]
    if value <= last["x"]:
        return last["y"]
    for point in points[1:]:
        if value <= point["x"]:
            span = (point["x"] - last["x"]) or 1.0
            return last["y"] + (point["y"] - last["y"]) * (value - last["x"]) / span
        last = point
    return last["y"]


def preview(image, look_id, strength=1.0):
    """`image` (a QImage, small) graded roughly the way the look does it. Only for the cards, never for the video."""
    from qt_api import QtGui
    _name, controls, wheels, curve = LOOKS[look_id]
    out = QtGui.QImage(image.size(), QtGui.QImage.Format_RGB32)
    exposure = 2.0 ** controls.get("exposure", 0.0)
    contrast = 1.0 + controls.get("contrast", 0.0) * 0.8
    saturation = controls.get("saturation", 1.0)
    vibrance = controls.get("vibrance", 0.0)
    temp, tint = controls.get("temperature", 0.0), controls.get("tint", 0.0)
    shadows, highlights = controls.get("shadows", 0.0), controls.get("highlights", 0.0)
    tints = {}
    for region, (colour, amount) in wheels.items():
        c = QtGui.QColor(colour)
        tints[region] = ((c.red() / 255.0 - 0.5) * amount * 0.9, (c.green() / 255.0 - 0.5) * amount * 0.9,
                         (c.blue() / 255.0 - 0.5) * amount * 0.9)
    points = [dict(p) for p in curve] if curve else None
    for y in range(image.height()):
        for x in range(image.width()):
            colour = QtGui.QColor(image.pixel(x, y))
            r, g, b = colour.red() / 255.0, colour.green() / 255.0, colour.blue() / 255.0
            r, g, b = r * exposure, g * exposure, b * exposure
            r, g, b = r + temp * 0.12, g - tint * 0.08, b - temp * 0.12
            luma = 0.299 * r + 0.587 * g + 0.114 * b
            lift = shadows * (1 - luma) ** 2 * 0.3 + highlights * luma ** 2 * 0.3
            r, g, b = r + lift, g + lift, b + lift
            r, g, b = (r - 0.5) * contrast + 0.5, (g - 0.5) * contrast + 0.5, (b - 0.5) * contrast + 0.5
            luma = _clamp(0.299 * r + 0.587 * g + 0.114 * b)
            chroma = max(r, g, b) - min(r, g, b)
            boost = saturation + vibrance * (1 - chroma)
            r, g, b = luma + (r - luma) * boost, luma + (g - luma) * boost, luma + (b - luma) * boost
            if "shadows" in tints:
                weight = (1 - luma) ** 2
                r, g, b = r + tints["shadows"][0] * weight, g + tints["shadows"][1] * weight, b + tints["shadows"][2] * weight
            if "highlights" in tints:
                weight = luma ** 2
                r, g, b = r + tints["highlights"][0] * weight, g + tints["highlights"][1] * weight, b + tints["highlights"][2] * weight
            if points:
                r, g, b = _curve(points, _clamp(r)), _curve(points, _clamp(g)), _curve(points, _clamp(b))
            if strength < 1.0:
                src = QtGui.QColor(image.pixel(x, y))
                r = src.red() / 255.0 * (1 - strength) + r * strength
                g = src.green() / 255.0 * (1 - strength) + g * strength
                b = src.blue() / 255.0 * (1 - strength) + b * strength
            out.setPixel(x, y, QtGui.QColor.fromRgbF(_clamp(r), _clamp(g), _clamp(b)).rgb())
    return out
