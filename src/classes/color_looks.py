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
    """`image` (a QImage, small) graded with the same math as the Color Grade effect. Only for the cards."""
    from qt_api import QtGui
    from classes.grade_math import grade, wheel_bias
    _name, controls, wheels, curve = LOOKS[look_id]
    biases = {}
    for region, (colour, amount) in wheels.items():
        c = QtGui.QColor(colour)
        biases[region] = wheel_bias((c.redF(), c.greenF(), c.blueF()), amount)
    points = [dict(p) for p in curve] if curve else None
    out = QtGui.QImage(image.size(), QtGui.QImage.Format_RGB32)
    cache = {}
    for y in range(image.height()):
        for x in range(image.width()):
            pixel = image.pixel(x, y) & 0xFFFFFF
            done = cache.get(pixel)
            if done is None:
                src = ((pixel >> 16) & 255) / 255.0, ((pixel >> 8) & 255) / 255.0, (pixel & 255) / 255.0
                r, g, b = grade(src, controls, biases)
                if points:
                    r, g, b = _curve(points, r), _curve(points, g), _curve(points, b)
                if strength < 1.0:
                    r, g, b = (s * (1 - strength) + c * strength for s, c in zip(src, (r, g, b)))
                done = QtGui.QColor.fromRgbF(_clamp(r), _clamp(g), _clamp(b)).rgb()
                cache[pixel] = done
            out.setPixel(x, y, done)
    return out
