/**
 * @file
 * @brief Source file for ColorGrade effect
 * @author Jonathan Thomas <jonathan@openshot.org>
 *
 * @ref License
 */

// Copyright (c) 2008-2026 OpenShot Studios, LLC
//
// SPDX-License-Identifier: LGPL-3.0-or-later

#include "ColorGrade.h"
#include "Exceptions.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <sstream>

using namespace openshot;

namespace {
constexpr float kInv255 = 1.0f / 255.0f;

struct WheelBiasParams {
	float red_delta;
	float green_delta;
	float blue_delta;
};

static inline float clamp01(float value) {
	return std::max(0.0f, std::min(1.0f, value));
}

static inline int clampByte(float value) {
	if (value <= 0.0f)
		return 0;
	if (value >= 255.0f)
		return 255;
	return static_cast<int>(value + 0.5f);
}

static std::string color_to_hex(const QColor& color) {
	return color.name(QColor::HexRgb).toStdString();
}

static std::array<float, 256> build_curve_lut(const AnimatedCurve& curve, int64_t frame_number) {
	std::array<float, 256> lut{};
	if (curve.enabled.GetValue(frame_number) < 0.5) {
		for (size_t i = 0; i < lut.size(); ++i)
			lut[i] = static_cast<float>(i) * kInv255;
		return lut;
	}

	const Keyframe sampled_curve = curve.BuildCurve(frame_number, 255.0);
	for (size_t i = 0; i < lut.size(); ++i) {
		lut[i] = clamp01(static_cast<float>(sampled_curve.GetValue(static_cast<int64_t>(i))));
	}
	return lut;
}

}

ColorGradeWheelEntry::ColorGradeWheelEntry()
	: color(QColor(Qt::white)), amount(0.0f), luma(0.0f) {}

Json::Value ColorGradeWheelEntry::JsonValue() const {
	Json::Value root(Json::objectValue);
	root["color"] = color_to_hex(QColor(
		color.red.GetInt(1),
		color.green.GetInt(1),
		color.blue.GetInt(1),
		color.alpha.GetInt(1)));
	root["color_keyframes"] = color.JsonValue();
	root["amount"] = amount.GetValue(1);
	root["amount_keyframes"] = amount.JsonValue();
	root["luma"] = luma.GetValue(1);
	root["luma_keyframes"] = luma.JsonValue();
	return root;
}

void ColorGradeWheelEntry::SetJsonValue(const Json::Value& root) {
	if (!root["color_keyframes"].isNull()) {
		color.SetJsonValue(root["color_keyframes"]);
	} else if (!root["color"].isNull()) {
		const QColor parsed(QString::fromStdString(root["color"].asString()));
		if (parsed.isValid())
			color = Color(parsed);
	}
	if (!root["amount_keyframes"].isNull())
		amount.SetJsonValue(root["amount_keyframes"]);
	else if (!root["amount"].isNull())
		amount = Keyframe(std::max(-1.0f, std::min(1.0f, root["amount"].asFloat())));
	if (!root["luma_keyframes"].isNull())
		luma.SetJsonValue(root["luma_keyframes"]);
	else if (!root["luma"].isNull())
		luma = Keyframe(std::max(-1.0f, std::min(1.0f, root["luma"].asFloat())));
}

QColor ColorGradeWheelEntry::GetColor(int64_t frame_number) const {
	return QColor(
		color.red.GetInt(frame_number),
		color.green.GetInt(frame_number),
		color.blue.GetInt(frame_number),
		color.alpha.GetInt(frame_number));
}

float ColorGradeWheelEntry::GetAmount(int64_t frame_number) const {
	return std::max(-1.0f, std::min(1.0f, static_cast<float>(amount.GetValue(frame_number))));
}

float ColorGradeWheelEntry::GetLuma(int64_t frame_number) const {
	return std::max(-1.0f, std::min(1.0f, static_cast<float>(luma.GetValue(frame_number))));
}

ColorGradeWheelsData::ColorGradeWheelsData()
	: enabled(1.0) {}

Json::Value ColorGradeWheelsData::JsonValue() const {
	Json::Value root(Json::objectValue);
	root["enabled"] = enabled.GetValue(1) >= 0.5;
	root["enabled_keyframes"] = enabled.JsonValue();
	root["global"] = global.JsonValue();
	root["shadows"] = shadows.JsonValue();
	root["midtones"] = midtones.JsonValue();
	root["highlights"] = highlights.JsonValue();
	return root;
}

void ColorGradeWheelsData::SetJsonValue(const Json::Value& root) {
	if (root["enabled"].isBool())
		enabled = Keyframe(root["enabled"].asBool() ? 1.0 : 0.0);
	else if (!root["enabled_keyframes"].isNull())
		enabled.SetJsonValue(root["enabled_keyframes"]);
	if (!root["global"].isNull())
		global.SetJsonValue(root["global"]);
	if (!root["shadows"].isNull())
		shadows.SetJsonValue(root["shadows"]);
	if (!root["midtones"].isNull())
		midtones.SetJsonValue(root["midtones"]);
	if (!root["highlights"].isNull())
		highlights.SetJsonValue(root["highlights"]);
}

std::string ColorGradeWheelsData::Summary(int64_t frame_number) const {
	return IsEnabled(frame_number) ? "Global / Shadows / Midtones / Highlights"
	                               : "Disabled";
}

bool ColorGradeWheelsData::IsEnabled(int64_t frame_number) const {
	return enabled.GetValue(frame_number) >= 0.5;
}

ColorGrade::ColorGrade()
	: temperature(0.0),
	  tint(0.0),
	  exposure(0.0),
	  contrast(0.0),
	  highlights(0.0),
	  shadows(0.0),
	  saturation(1.0),
	  vibrance(0.0),
	  mix(1.0),
	  lut_intensity(1.0),
	  lut_path(""),
	  lut_dirty(true)
{
	init_effect_details();
}

void ColorGrade::init_effect_details() {
	InitEffectInfo();
	info.class_name = "ColorGrade";
	info.name = "Color Grade";
	info.description = "Unified color grading effect with curves, wheels and LUT support.";
	info.has_audio = false;
	info.has_video = true;
}

float ColorGrade::Clamp01(float value) {
	return clamp01(value);
}

void ColorGrade::sync_lut_effect() {
	if (!lut_dirty)
		return;

	Json::Value payload(Json::objectValue);
	payload["lut_path"] = lut_path;
	payload["intensity"] = lut_intensity.JsonValue();
	payload["intensity_r"] = Keyframe(1.0).JsonValue();
	payload["intensity_g"] = Keyframe(1.0).JsonValue();
	payload["intensity_b"] = Keyframe(1.0).JsonValue();
	lut_effect.SetJsonValue(payload);
	lut_dirty = false;
}

// ------------------------------------------------------------------ the grade
//
// How this works (the same ideas Resolve, Lightroom and OCIO-based pipelines use):
//
//  1. The picture is treated as sRGB / Rec.709 display values and decoded to LINEAR light in floating point.
//  2. White balance is a real chromatic adaptation (Bradford, in LMS cone space): temperature moves the assumed
//     scene light along the daylight locus in mireds, tint moves it across the locus (green <-> magenta). A plain
//     "multiply red up, blue down" cast is what made the old grade look yellow; adaptation keeps greys neutral.
//  3. Exposure is a gain in stops (linear light).
//  4. Contrast, shadows and highlights move the LUMINANCE only and scale R, G and B together, so they never
//     change hue or saturation.
//  5. Values go back to display encoding; saturation and vibrance work there (this is where artists expect them).
//  6. The wheels follow ASC-CDL / lift-gamma-gain behaviour: global = offset, shadows = lift, midtones = gamma,
//     highlights = gain. A wheel's colour is made luminance-neutral so tinting never changes brightness.
//  7. Anything outside 0..1 is brought back by blending toward its own brightness (not by clipping channels one
//     by one, which turns warm highlights yellow).
//
// Every control is evaluated once per lattice point of a 65x65x65 cube in floating point with no clipping between
// steps. Pixels only look the cube up (tetrahedral interpolation), so a heavy grade costs the same as a light one
// and preview and export run exactly the same code. The cube is rebuilt only when a control changes.
// Curves and the mix with the original are applied per pixel afterwards, and the result is dithered by less than
// one 8-bit step so smooth gradients (skies) do not band after a strong grade.
namespace {
constexpr int kCube = 65;
constexpr float kMidGrey = 0.18f;

struct Mat3 { float m[9]; };

static Mat3 mat_mul(const Mat3& a, const Mat3& b) {
	Mat3 r{};
	for (int i = 0; i < 3; ++i)
		for (int j = 0; j < 3; ++j)
			r.m[i * 3 + j] = a.m[i * 3 + 0] * b.m[0 * 3 + j] + a.m[i * 3 + 1] * b.m[1 * 3 + j] + a.m[i * 3 + 2] * b.m[2 * 3 + j];
	return r;
}

static const Mat3 kRgbToXyz = {{0.4124564f, 0.3575761f, 0.1804375f, 0.2126729f, 0.7151522f, 0.0721750f, 0.0193339f, 0.1191920f, 0.9503041f}};
static const Mat3 kXyzToRgb = {{3.2404542f, -1.5371385f, -0.4985314f, -0.9692660f, 1.8760108f, 0.0415560f, 0.0556434f, -0.2040259f, 1.0572252f}};
static const Mat3 kBradford = {{0.8951f, 0.2664f, -0.1614f, -0.7502f, 1.7135f, 0.0367f, 0.0389f, -0.0685f, 1.0296f}};
static const Mat3 kBradfordInv = {{0.9869929f, -0.1470543f, 0.1599627f, 0.4323053f, 0.5183603f, 0.0492912f, -0.0085287f, 0.0400428f, 0.9684867f}};

static inline float srgb_to_linear(float v) {
	if (v <= 0.04045f)
		return v / 12.92f;
	return std::pow((v + 0.055f) / 1.055f, 2.4f);
}

// Display encoding that tolerates values outside 0..1 (mirrored around zero) so nothing is lost between steps.
static inline float linear_to_srgb(float v) {
	const float a = std::fabs(v);
	const float e = a <= 0.0031308f ? a * 12.92f : 1.055f * std::pow(a, 1.0f / 2.4f) - 0.055f;
	return v < 0.0f ? -e : e;
}

static inline float smoothstep(float edge0, float edge1, float x) {
	const float t = clamp01((x - edge0) / (edge1 - edge0));
	return t * t * (3.0f - 2.0f * t);
}

static inline float luminance(float r, float g, float b) {
	return 0.2126f * r + 0.7152f * g + 0.0722f * b;
}

// Colour of the daylight (Planckian) locus at a correlated colour temperature, in CIE 1960 uv (Kim et al. fit).
static void locus_uv(float T, float& u, float& v) {
	T = std::max(1700.0f, std::min(24000.0f, T));
	const float t1 = 1.0f / T, t2 = t1 * t1, t3 = t2 * t1;
	float x;
	if (T <= 4000.0f)
		x = -0.2661239e9f * t3 - 0.2343589e6f * t2 + 0.8776956e3f * t1 + 0.179910f;
	else
		x = -3.0258469e9f * t3 + 2.1070379e6f * t2 + 0.2226347e3f * t1 + 0.240390f;
	float y;
	if (T <= 2222.0f)
		y = -1.1063814f * x * x * x - 1.34811020f * x * x + 2.18555832f * x - 0.20219683f;
	else if (T <= 4000.0f)
		y = -0.9549476f * x * x * x - 1.37418593f * x * x + 2.09137015f * x - 0.16748867f;
	else
		y = 3.0817580f * x * x * x - 5.87338670f * x * x + 3.75112997f * x - 0.37001483f;
	const float d = -2.0f * x + 12.0f * y + 3.0f;
	u = 4.0f * x / d;
	v = 6.0f * y / d;
}

// The linear-RGB matrix that white-balances by temperature (-1 cool .. +1 warm) and tint (-1 green .. +1 magenta).
// The "scene light" is moved away from D65 and then adapted back to D65, so a warm setting makes the picture warmer.
static Mat3 white_balance_matrix(float temperature, float tint) {
	const float mired = 1.0e6f / 6504.0f - temperature * 70.0f;
	const float T = 1.0e6f / mired;
	float u, v, u2, v2;
	locus_uv(T, u, v);
	locus_uv(T * 1.02f, u2, v2);
	float nu = -(v2 - v), nv = u2 - u;
	const float len = std::sqrt(nu * nu + nv * nv);
	nu /= len;
	nv /= len;
	if (nv < 0.0f) { nu = -nu; nv = -nv; }    // the normal points toward green
	// D65 sits a hair above the Planckian locus; start from it so temperature 0 / tint 0 is exactly neutral and
	// moving temperature does not add a green or magenta drift.
	{
		const float dx = 0.3127f, dy = 0.3290f, dd = -2.0f * dx + 12.0f * dy + 3.0f;
		float bu, bv;
		locus_uv(6504.0f, bu, bv);
		u += 4.0f * dx / dd - bu;
		v += 6.0f * dy / dd - bv;
	}
	u += nu * tint * 0.02f;
	v += nv * tint * 0.02f;
	const float den = 2.0f * u - 8.0f * v + 4.0f;
	const float x = 3.0f * u / den, y = 2.0f * v / den;
	const float src[3] = {x / y, 1.0f, (1.0f - x - y) / y};
	const float dst[3] = {0.95047f, 1.0f, 1.08883f};
	float ls[3], ld[3];
	for (int i = 0; i < 3; ++i) {
		ls[i] = kBradford.m[i * 3] * src[0] + kBradford.m[i * 3 + 1] * src[1] + kBradford.m[i * 3 + 2] * src[2];
		ld[i] = kBradford.m[i * 3] * dst[0] + kBradford.m[i * 3 + 1] * dst[1] + kBradford.m[i * 3 + 2] * dst[2];
	}
	Mat3 scale{};
	scale.m[0] = ld[0] / ls[0];
	scale.m[4] = ld[1] / ls[1];
	scale.m[8] = ld[2] / ls[2];
	return mat_mul(kXyzToRgb, mat_mul(kBradfordInv, mat_mul(scale, mat_mul(kBradford, kRgbToXyz))));
}

struct GradeKey {
	float temperature, tint, exposure, contrast, highlights, shadows, saturation, vibrance;
	WheelBiasParams offset, lift, gamma, gain;
	Mat3 wb;
	bool has_wb;
};

// A wheel's three numbers are (colour push + brightness) per channel. Split them: the mean is the brightness, the
// rest is a luminance-neutral colour push.
static inline void split_wheel(const WheelBiasParams& w, float& luma, float d[3]) {
	luma = (w.red_delta + w.green_delta + w.blue_delta) / 3.0f;
	d[0] = w.red_delta - luma;
	d[1] = w.green_delta - luma;
	d[2] = w.blue_delta - luma;
}

static void grade_point(const GradeKey& k, float& r, float& g, float& b) {
	r = srgb_to_linear(r);
	g = srgb_to_linear(g);
	b = srgb_to_linear(b);

	if (k.has_wb) {
		const float nr = k.wb.m[0] * r + k.wb.m[1] * g + k.wb.m[2] * b;
		const float ng = k.wb.m[3] * r + k.wb.m[4] * g + k.wb.m[5] * b;
		const float nb = k.wb.m[6] * r + k.wb.m[7] * g + k.wb.m[8] * b;
		r = nr; g = ng; b = nb;
	}

	const float gain = std::pow(2.0f, k.exposure);
	r *= gain;
	g *= gain;
	b *= gain;

	// Contrast, shadows and highlights act on brightness only; the colour is scaled with it.
	if (k.contrast != 0.0f || k.shadows != 0.0f || k.highlights != 0.0f) {
		const float y = luminance(r, g, b);
		if (y > 1e-6f) {
			float y2 = y;
			if (k.contrast != 0.0f) {
				const float slope = std::max(0.15f, 1.0f + k.contrast);
				y2 = kMidGrey * std::pow(y2 / kMidGrey, slope);
			}
			if (k.shadows != 0.0f || k.highlights != 0.0f) {
				const float stops = std::log2(std::max(1e-6f, y2) / kMidGrey);
				const float shadow_mask = 1.0f - smoothstep(-5.0f, 0.5f, stops);
				const float highlight_mask = smoothstep(-0.5f, 2.5f, stops);
				y2 *= std::pow(2.0f, 2.0f * (k.shadows * shadow_mask + k.highlights * highlight_mask));
			}
			const float scale = std::min(64.0f, y2 / y);
			r *= scale;
			g *= scale;
			b *= scale;
		}
	}

	r = linear_to_srgb(r);
	g = linear_to_srgb(g);
	b = linear_to_srgb(b);

	// Saturation and vibrance around the pixel's brightness in display encoding. Vibrance lifts dull colours more.
	if (k.saturation != 1.0f || k.vibrance != 0.0f) {
		const float y = luminance(r, g, b);
		const float hi = std::max(r, std::max(g, b));
		const float lo = std::min(r, std::min(g, b));
		const float chroma = hi > 1e-6f ? clamp01((hi - lo) / hi) : 0.0f;
		const float vib = 1.0f + k.vibrance * (1.0f - chroma) * (1.0f - chroma);
		const float sat = std::max(0.0f, k.saturation * vib);
		r = y + (r - y) * sat;
		g = y + (g - y) * sat;
		b = y + (b - y) * sat;
	}

	// Wheels (display encoding): offset, lift, gamma and gain, in the order a colourist's primaries work.
	{
		float lo_l, lo_d[3], li_l, li_d[3], ga_l, ga_d[3], gn_l, gn_d[3];
		split_wheel(k.offset, lo_l, lo_d);
		split_wheel(k.lift, li_l, li_d);
		split_wheel(k.gamma, ga_l, ga_d);
		split_wheel(k.gain, gn_l, gn_d);
		float* c[3] = {&r, &g, &b};
		for (int i = 0; i < 3; ++i) {
			float v = *c[i];
			v += 0.20f * (lo_d[i] + lo_l);
			v += 0.30f * (li_d[i] + li_l) * (1.0f - clamp01(v));
			v *= std::exp(0.8f * gn_d[i]) * std::max(0.0f, 1.0f + 0.8f * gn_l);
			if (v > 0.0f && (ga_d[i] != 0.0f || ga_l != 0.0f))
				v = std::pow(v, std::exp(-0.7f * (ga_d[i] + ga_l)));
			*c[i] = v;
		}
	}

	// Bring everything back inside 0..1 without turning the colour: below black or above white the pixel is blended
	// toward grey of the same brightness until it fits.
	{
		const float y = luminance(r, g, b);
		const float lo = std::min(r, std::min(g, b));
		if (lo < 0.0f) {
			if (y <= 0.0f) {
				r = g = b = 0.0f;
			} else {
				const float t = y / (y - lo);
				r = y + (r - y) * t;
				g = y + (g - y) * t;
				b = y + (b - y) * t;
			}
		}
		const float hi = std::max(r, std::max(g, b));
		if (hi > 1.0f) {
			const float y2 = luminance(r, g, b);
			if (y2 >= 1.0f) {
				r = g = b = 1.0f;
			} else {
				const float t = (1.0f - y2) / (hi - y2);
				r = y2 + (r - y2) * t;
				g = y2 + (g - y2) * t;
				b = y2 + (b - y2) * t;
			}
		}
	}
	r = clamp01(r);
	g = clamp01(g);
	b = clamp01(b);
}

static GradeKey key_from_vector(const std::vector<float>& v) {
	GradeKey k{};
	k.temperature = v[0]; k.tint = v[1]; k.exposure = v[2]; k.contrast = v[3];
	k.highlights = v[4]; k.shadows = v[5]; k.saturation = v[6]; k.vibrance = v[7];
	WheelBiasParams* wheels[4] = {&k.offset, &k.lift, &k.gamma, &k.gain};
	for (int i = 0; i < 4; ++i)
		*wheels[i] = {v[8 + i * 3], v[9 + i * 3], v[10 + i * 3]};
	k.has_wb = std::fabs(k.temperature) > 1e-5f || std::fabs(k.tint) > 1e-5f;
	if (k.has_wb)
		k.wb = white_balance_matrix(k.temperature, k.tint);
	return k;
}

// Tetrahedral interpolation in the cube (the method grading apps use for 3D LUTs).
static inline void sample_cube(const float* cube, float r, float g, float b, float& out_r, float& out_g, float& out_b) {
	const float scale = static_cast<float>(kCube - 1);
	const float fr = r * scale, fg = g * scale, fb = b * scale;
	const int r0 = std::min(kCube - 2, static_cast<int>(fr));
	const int g0 = std::min(kCube - 2, static_cast<int>(fg));
	const int b0 = std::min(kCube - 2, static_cast<int>(fb));
	const float dr = fr - r0, dg = fg - g0, db = fb - b0;
	const auto at = [cube](int ri, int gi, int bi) {
		return cube + 3 * ((bi * kCube + gi) * kCube + ri);
	};
	const float* c000 = at(r0, g0, b0);
	const float* c111 = at(r0 + 1, g0 + 1, b0 + 1);
	const float* a;
	const float* bb;
	float w0, w1, w2, w3;
	if (dr >= dg) {
		if (dg >= db) {        // r > g > b
			a = at(r0 + 1, g0, b0); bb = at(r0 + 1, g0 + 1, b0);
			w0 = 1.0f - dr; w1 = dr - dg; w2 = dg - db; w3 = db;
		} else if (dr >= db) { // r > b > g
			a = at(r0 + 1, g0, b0); bb = at(r0 + 1, g0, b0 + 1);
			w0 = 1.0f - dr; w1 = dr - db; w2 = db - dg; w3 = dg;
		} else {               // b > r > g
			a = at(r0, g0, b0 + 1); bb = at(r0 + 1, g0, b0 + 1);
			w0 = 1.0f - db; w1 = db - dr; w2 = dr - dg; w3 = dg;
		}
	} else {
		if (db >= dg) {        // b > g > r
			a = at(r0, g0, b0 + 1); bb = at(r0, g0 + 1, b0 + 1);
			w0 = 1.0f - db; w1 = db - dg; w2 = dg - dr; w3 = dr;
		} else if (db >= dr) { // g > b > r
			a = at(r0, g0 + 1, b0); bb = at(r0, g0 + 1, b0 + 1);
			w0 = 1.0f - dg; w1 = dg - db; w2 = db - dr; w3 = dr;
		} else {               // g > r > b
			a = at(r0, g0 + 1, b0); bb = at(r0 + 1, g0 + 1, b0);
			w0 = 1.0f - dg; w1 = dg - dr; w2 = dr - db; w3 = db;
		}
	}
	out_r = w0 * c000[0] + w1 * a[0] + w2 * bb[0] + w3 * c111[0];
	out_g = w0 * c000[1] + w1 * a[1] + w2 * bb[1] + w3 * c111[1];
	out_b = w0 * c000[2] + w1 * a[2] + w2 * bb[2] + w3 * c111[2];
}

static inline float sample_curve_smooth(const std::array<float, 256>& lut, float value) {
	const float pos = clamp01(value) * 255.0f;
	const int i = std::min(254, static_cast<int>(pos));
	const float t = pos - static_cast<float>(i);
	return lut[i] + (lut[i + 1] - lut[i]) * t;
}

// Position-based noise in [0,1): the same pixel gets the same value in the preview and in the export.
static inline float dither_noise(uint32_t n) {
	n ^= n >> 16; n *= 0x7feb352du;
	n ^= n >> 15; n *= 0x846ca68bu;
	n ^= n >> 16;
	return static_cast<float>(n & 0xFFFFu) * (1.0f / 65536.0f);
}

// What a wheel hands the grade: its colour push (zero-mean, so it never changes brightness) plus its brightness.
static WheelBiasParams wheel_params(const ColorGradeWheelEntry& wheel, int64_t frame_number) {
	const QColor color = wheel.GetColor(frame_number);
	const float cr = color.redF(), cg = color.greenF(), cb = color.blueF();
	const float avg = (cr + cg + cb) / 3.0f;
	const float amount = wheel.GetAmount(frame_number);
	const float luma = wheel.GetLuma(frame_number);
	return {(cr - avg) * amount + luma, (cg - avg) * amount + luma, (cb - avg) * amount + luma};
}
}

std::shared_ptr<const std::vector<float>> ColorGrade::grade_cube(const std::vector<float>& key) {
	{
		std::lock_guard<std::mutex> lock(cube_mutex);
		if (cube && key == cube_key)
			return cube;
	}
	const GradeKey k = key_from_vector(key);
	auto table = std::make_shared<std::vector<float>>(kCube * kCube * kCube * 3);
	float* out = table->data();
	#pragma omp parallel for schedule(static)
	for (int bi = 0; bi < kCube; ++bi) {
		for (int gi = 0; gi < kCube; ++gi) {
			for (int ri = 0; ri < kCube; ++ri) {
				float r = ri / static_cast<float>(kCube - 1);
				float g = gi / static_cast<float>(kCube - 1);
				float b = bi / static_cast<float>(kCube - 1);
				grade_point(k, r, g, b);
				float* cell = out + 3 * ((bi * kCube + gi) * kCube + ri);
				cell[0] = r; cell[1] = g; cell[2] = b;
			}
		}
	}
	std::lock_guard<std::mutex> lock(cube_mutex);
	cube_key = key;
	cube = table;
	return cube;
}

std::shared_ptr<openshot::Frame> ColorGrade::GetFrame(std::shared_ptr<openshot::Frame> frame, int64_t frame_number) {
	std::shared_ptr<QImage> frame_image = frame->GetImage();
	if (!frame_image)
		return frame;

	const auto value = [frame_number](const Keyframe& keyframe, float low, float high) {
		return std::max(low, std::min(high, static_cast<float>(keyframe.GetValue(frame_number))));
	};
	std::vector<float> key = {
		value(temperature, -1.0f, 1.0f), value(tint, -1.0f, 1.0f), value(exposure, -4.0f, 4.0f),
		value(contrast, -1.0f, 2.0f), value(highlights, -1.0f, 1.0f), value(shadows, -1.0f, 1.0f),
		value(saturation, 0.0f, 4.0f), value(vibrance, -1.0f, 1.0f),
	};
	const bool wheels_enabled = wheels.IsEnabled(frame_number);
	const ColorGradeWheelEntry* entries[4] = {&wheels.global, &wheels.shadows, &wheels.midtones, &wheels.highlights};
	for (const ColorGradeWheelEntry* entry : entries) {
		const WheelBiasParams w = wheels_enabled ? wheel_params(*entry, frame_number) : WheelBiasParams{0.0f, 0.0f, 0.0f};
		key.push_back(w.red_delta);
		key.push_back(w.green_delta);
		key.push_back(w.blue_delta);
	}
	const float mix_value = value(mix, 0.0f, 1.0f);
	const bool curves_on = curve_all.enabled.GetValue(frame_number) >= 0.5 || curve_red.enabled.GetValue(frame_number) >= 0.5 ||
		curve_green.enabled.GetValue(frame_number) >= 0.5 || curve_blue.enabled.GetValue(frame_number) >= 0.5;
	bool neutral = true;
	for (size_t i = 0; i < key.size(); ++i) {
		const float rest = (i == 6) ? 1.0f : 0.0f;
		if (std::abs(key[i] - rest) > 1e-5f) {
			neutral = false;
			break;
		}
	}

	if ((neutral && !curves_on) || mix_value <= 0.0f) {
		if (!lut_path.empty() && lut_intensity.GetValue(frame_number) > 0.0) {
			sync_lut_effect();
			return lut_effect.GetFrame(frame, frame_number);
		}
		return frame;
	}

	const std::shared_ptr<const std::vector<float>> table = neutral ? nullptr : grade_cube(key);
	const float* cube_data = table ? table->data() : nullptr;
	const std::array<float, 256> curve_all_lut = build_curve_lut(curve_all, frame_number);
	const std::array<float, 256> curve_red_lut = build_curve_lut(curve_red, frame_number);
	const std::array<float, 256> curve_green_lut = build_curve_lut(curve_green, frame_number);
	const std::array<float, 256> curve_blue_lut = build_curve_lut(curve_blue, frame_number);
	const float inverse_mix = 1.0f - mix_value;

	unsigned char* pixels = reinterpret_cast<unsigned char*>(frame_image->bits());
	const int pixel_count = frame_image->width() * frame_image->height();

	#pragma omp parallel for if(pixel_count >= 16384) schedule(static)
	for (int pixel = 0; pixel < pixel_count; ++pixel) {
		const int idx = pixel * 4;
		const int A = pixels[idx + 3];
		if (A <= 0)
			continue;
		const float unpremultiply = 1.0f / static_cast<float>(A);
		const float original_r = clamp01(pixels[idx + 0] * unpremultiply);
		const float original_g = clamp01(pixels[idx + 1] * unpremultiply);
		const float original_b = clamp01(pixels[idx + 2] * unpremultiply);

		float R = original_r, G = original_g, B = original_b;
		if (cube_data)
			sample_cube(cube_data, original_r, original_g, original_b, R, G, B);
		if (curves_on) {
			R = sample_curve_smooth(curve_all_lut, R);
			G = sample_curve_smooth(curve_all_lut, G);
			B = sample_curve_smooth(curve_all_lut, B);
			R = sample_curve_smooth(curve_red_lut, R);
			G = sample_curve_smooth(curve_green_lut, G);
			B = sample_curve_smooth(curve_blue_lut, B);
		}
		if (inverse_mix > 0.0f) {
			R = original_r * inverse_mix + R * mix_value;
			G = original_g * inverse_mix + G * mix_value;
			B = original_b * inverse_mix + B * mix_value;
		}
		// Round at random (by pixel position) instead of always to nearest: no banding in smooth gradients.
		const float alpha_scale = static_cast<float>(A);
		const uint32_t seed = static_cast<uint32_t>(pixel) * 3u;
		const auto quantise = [A](float value, float noise) {
			const int q = static_cast<int>(value + noise);
			return static_cast<unsigned char>(std::max(0, std::min(A, q)));
		};
		pixels[idx + 0] = quantise(R * alpha_scale, dither_noise(seed));
		pixels[idx + 1] = quantise(G * alpha_scale, dither_noise(seed + 1u));
		pixels[idx + 2] = quantise(B * alpha_scale, dither_noise(seed + 2u));
	}

	if (!lut_path.empty() && lut_intensity.GetValue(frame_number) > 0.0) {
		sync_lut_effect();
		frame = lut_effect.GetFrame(frame, frame_number);
	}

	return frame;
}

std::string ColorGrade::Json() const {
	return JsonValue().toStyledString();
}

Json::Value ColorGrade::JsonValue() const {
	Json::Value root = EffectBase::JsonValue();
	root["type"] = info.class_name;
	root["temperature"] = temperature.JsonValue();
	root["tint"] = tint.JsonValue();
	root["exposure"] = exposure.JsonValue();
	root["contrast"] = contrast.JsonValue();
	root["highlights"] = highlights.JsonValue();
	root["shadows"] = shadows.JsonValue();
	root["saturation"] = saturation.JsonValue();
	root["vibrance"] = vibrance.JsonValue();
	root["mix"] = mix.JsonValue();
	root["wheels"] = wheels.JsonValue();
	root["curve_all"] = curve_all.JsonValue();
	root["curve_red"] = curve_red.JsonValue();
	root["curve_green"] = curve_green.JsonValue();
	root["curve_blue"] = curve_blue.JsonValue();
	root["lut_path"] = lut_path;
	root["lut_intensity"] = lut_intensity.JsonValue();
	return root;
}

void ColorGrade::SetJson(const std::string value) {
	try {
		const Json::Value root = openshot::stringToJson(value);
		SetJsonValue(root);
	} catch (...) {
		throw InvalidJSON("Invalid JSON for ColorGrade effect");
	}
}

void ColorGrade::SetJsonValue(const Json::Value root) {
	EffectBase::SetJsonValue(root);

	if (!root["temperature"].isNull())
		temperature.SetJsonValue(root["temperature"]);
	if (!root["tint"].isNull())
		tint.SetJsonValue(root["tint"]);
	if (!root["exposure"].isNull())
		exposure.SetJsonValue(root["exposure"]);
	if (!root["contrast"].isNull())
		contrast.SetJsonValue(root["contrast"]);
	if (!root["highlights"].isNull())
		highlights.SetJsonValue(root["highlights"]);
	if (!root["shadows"].isNull())
		shadows.SetJsonValue(root["shadows"]);
	if (!root["saturation"].isNull())
		saturation.SetJsonValue(root["saturation"]);
	if (!root["vibrance"].isNull())
		vibrance.SetJsonValue(root["vibrance"]);
	if (!root["mix"].isNull())
		mix.SetJsonValue(root["mix"]);
	if (!root["wheels"].isNull())
		wheels.SetJsonValue(root["wheels"]);
	if (!root["curve_all"].isNull())
		curve_all.SetJsonValue(root["curve_all"]);
	if (!root["curve_red"].isNull())
		curve_red.SetJsonValue(root["curve_red"]);
	if (!root["curve_green"].isNull())
		curve_green.SetJsonValue(root["curve_green"]);
	if (!root["curve_blue"].isNull())
		curve_blue.SetJsonValue(root["curve_blue"]);
	if (!root["lut_path"].isNull()) {
		lut_path = root["lut_path"].asString();
		lut_dirty = true;
	}
	if (!root["lut_intensity"].isNull()) {
		lut_intensity.SetJsonValue(root["lut_intensity"]);
		lut_dirty = true;
	}
}

std::string ColorGrade::PropertiesJSON(int64_t requested_frame) const {
	Json::Value root = BasePropertiesJSON(requested_frame);

	root["temperature"] = add_property_json("Temperature", temperature.GetValue(requested_frame), "float", "", &temperature, -1.0, 1.0, false, requested_frame);
	root["tint"] = add_property_json("Tint", tint.GetValue(requested_frame), "float", "", &tint, -1.0, 1.0, false, requested_frame);
	root["exposure"] = add_property_json("Exposure", exposure.GetValue(requested_frame), "float", "", &exposure, -2.0, 2.0, false, requested_frame);
	root["contrast"] = add_property_json("Contrast", contrast.GetValue(requested_frame), "float", "", &contrast, -1.0, 1.0, false, requested_frame);
	root["highlights"] = add_property_json("Highlights", highlights.GetValue(requested_frame), "float", "", &highlights, -1.0, 1.0, false, requested_frame);
	root["shadows"] = add_property_json("Shadows", shadows.GetValue(requested_frame), "float", "", &shadows, -1.0, 1.0, false, requested_frame);
	root["saturation"] = add_property_json("Saturation", saturation.GetValue(requested_frame), "float", "", &saturation, 0.0, 4.0, false, requested_frame);
	root["vibrance"] = add_property_json("Vibrance", vibrance.GetValue(requested_frame), "float", "", &vibrance, -1.0, 1.0, false, requested_frame);
	root["mix"] = add_property_json("Mix", mix.GetValue(requested_frame), "float", "", &mix, 0.0, 1.0, false, requested_frame);

	root["wheels"] = add_property_json("Color Wheels", 0.0, "colorgrade_wheels", wheels.Summary(requested_frame), NULL, 0.0, 1.0, false, requested_frame);
	root["wheels"]["wheels"] = wheels.JsonValue();
	root["wheels"]["summary"] = wheels.Summary(requested_frame);

	root["curve_all"] = add_property_json("Curve: All", 0.0, "colorgrade_curve", curve_all.Summary(requested_frame), NULL, 0.0, 1.0, false, requested_frame);
	root["curve_all"]["curve"] = curve_all.JsonValue();
	root["curve_all"]["channel"] = "all";
	root["curve_all"]["summary"] = curve_all.Summary(requested_frame);

	root["curve_red"] = add_property_json("Curve: Red", 0.0, "colorgrade_curve", curve_red.Summary(requested_frame), NULL, 0.0, 1.0, false, requested_frame);
	root["curve_red"]["curve"] = curve_red.JsonValue();
	root["curve_red"]["channel"] = "red";
	root["curve_red"]["summary"] = curve_red.Summary(requested_frame);

	root["curve_green"] = add_property_json("Curve: Green", 0.0, "colorgrade_curve", curve_green.Summary(requested_frame), NULL, 0.0, 1.0, false, requested_frame);
	root["curve_green"]["curve"] = curve_green.JsonValue();
	root["curve_green"]["channel"] = "green";
	root["curve_green"]["summary"] = curve_green.Summary(requested_frame);

	root["curve_blue"] = add_property_json("Curve: Blue", 0.0, "colorgrade_curve", curve_blue.Summary(requested_frame), NULL, 0.0, 1.0, false, requested_frame);
	root["curve_blue"]["curve"] = curve_blue.JsonValue();
	root["curve_blue"]["channel"] = "blue";
	root["curve_blue"]["summary"] = curve_blue.Summary(requested_frame);

	root["lut_path"] = add_property_json("LUT File", 0.0, "string", lut_path, NULL, 0, 0, false, requested_frame);
	root["lut_intensity"] = add_property_json("LUT Intensity", lut_intensity.GetValue(requested_frame), "float", "", &lut_intensity, 0.0, 1.0, false, requested_frame);

	return root.toStyledString();
}
