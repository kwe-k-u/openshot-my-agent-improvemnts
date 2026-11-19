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
// Every control is worked out once per lattice point of a 33x33x33 table, in floating point, with no clipping
// between steps. Each pixel then only looks the table up (tetrahedral interpolation, four reads), so a heavy grade
// costs about the same per pixel as a light one, and the table is only rebuilt when a control changes.
//
// Order, close to a film grade:
//   decode to linear light -> white balance (temperature, tint) -> exposure (stops) -> contrast around middle grey
//   in log space -> shadows / highlights (soft tonal masks) -> saturation and vibrance -> encode for display with a
//   soft highlight shoulder -> offset / lift / gain / gamma wheels.
// The curves and the mix with the original are applied per pixel afterwards, at full precision.
namespace {
constexpr int kCube = 33;
constexpr float kMidGrey = 0.18f;

static inline float srgb_to_linear(float v) {
	if (v <= 0.04045f)
		return v / 12.92f;
	return std::pow((v + 0.055f) / 1.055f, 2.4f);
}

static inline float linear_to_srgb(float v) {
	if (v <= 0.0f)
		return 0.0f;
	if (v <= 0.0031308f)
		return v * 12.92f;
	return 1.055f * std::pow(v, 1.0f / 2.4f) - 0.055f;
}

static inline float smoothstep(float edge0, float edge1, float x) {
	const float t = clamp01((x - edge0) / (edge1 - edge0));
	return t * t * (3.0f - 2.0f * t);
}

static inline float luminance(float r, float g, float b) {
	return 0.2126f * r + 0.7152f * g + 0.0722f * b;
}

struct GradeKey {
	float temperature, tint, exposure, contrast, highlights, shadows, saturation, vibrance;
	WheelBiasParams offset, lift, gamma, gain;
};

static void grade_point(const GradeKey& k, float& r, float& g, float& b) {
	r = srgb_to_linear(r);
	g = srgb_to_linear(g);
	b = srgb_to_linear(b);

	// White balance: channel gains in linear light. Warm leans to amber/orange, cool to blue; tint is green to
	// magenta. The gains are normalised so the picture keeps its brightness.
	{
		const float gr = std::exp(1.2f * k.temperature + 0.3f * k.tint);
		const float gg = std::exp(0.15f * k.temperature - 0.8f * k.tint);
		const float gb = std::exp(-1.6f * k.temperature + 0.3f * k.tint);
		const float norm = 1.0f / luminance(gr, gg, gb);
		r *= gr * norm;
		g *= gg * norm;
		b *= gb * norm;
	}

	// Exposure in real stops.
	const float gain = std::pow(2.0f, k.exposure);
	r *= gain;
	g *= gain;
	b *= gain;

	// Contrast: a straight line in log space through middle grey, so blacks and whites are pushed apart evenly and
	// middle grey stays put. Per channel, as film does, so more contrast also adds a little richness.
	if (k.contrast != 0.0f) {
		const float slope = std::max(0.15f, 1.0f + k.contrast);
		const auto contrast = [slope](float v) {
			if (v <= 0.0f)
				return v;
			return kMidGrey * std::pow(v / kMidGrey, slope);
		};
		r = contrast(r);
		g = contrast(g);
		b = contrast(b);
	}

	// Shadows and highlights: soft masks over the picture's brightness in stops, applied as a gain on all three
	// channels so colours keep their hue. Up to two stops either way.
	if (k.shadows != 0.0f || k.highlights != 0.0f) {
		const float y = std::max(1e-6f, luminance(r, g, b));
		const float stops = std::log2(y / kMidGrey);
		const float shadow_mask = 1.0f - smoothstep(-5.0f, 0.5f, stops);
		const float highlight_mask = smoothstep(-0.5f, 2.5f, stops);
		const float tone = std::pow(2.0f, 2.0f * (k.shadows * shadow_mask + k.highlights * highlight_mask));
		r *= tone;
		g *= tone;
		b *= tone;
	}

	// Saturation and vibrance, around the pixel's own brightness. Vibrance boosts dull colours more than strong ones.
	{
		const float y = luminance(r, g, b);
		const float hi = std::max(r, std::max(g, b));
		const float lo = std::min(r, std::min(g, b));
		const float chroma = hi > 1e-6f ? (hi - lo) / hi : 0.0f;
		const float vib = 1.0f + k.vibrance * (1.0f - chroma) * (1.0f - chroma);
		const float sat = std::max(0.0f, k.saturation * vib);
		r = y + (r - y) * sat;
		g = y + (g - y) * sat;
		b = y + (b - y) * sat;
	}

	// Back to display values, rolling bright values off instead of clipping them hard.
	r = linear_to_srgb(std::max(0.0f, r));
	g = linear_to_srgb(std::max(0.0f, g));
	b = linear_to_srgb(std::max(0.0f, b));
	{
		const float knee = 0.86f;
		const float hi = std::max(r, std::max(g, b));
		if (hi > knee) {
			const float room = 1.0f - knee;
			const float rolled = knee + room * std::tanh((hi - knee) / room);
			const float scale = rolled / hi;
			r *= scale;
			g *= scale;
			b *= scale;
		}
	}

	// Wheels: offset (global), lift (shadows), gain (highlights) and gamma (midtones), per channel.
	const auto wheels = [](float v, float offset, float lift, float gamma, float gain) {
		v += offset;
		v = v + lift * (1.0f - v);
		v *= std::max(0.0f, 1.0f + 1.5f * gain);
		if (gamma != 0.0f && v > 0.0f)
			v = std::pow(v, 1.0f / std::max(0.2f, 1.0f + 2.0f * gamma));
		return v;
	};
	r = wheels(r, k.offset.red_delta, k.lift.red_delta, k.gamma.red_delta, k.gain.red_delta);
	g = wheels(g, k.offset.green_delta, k.lift.green_delta, k.gamma.green_delta, k.gain.green_delta);
	b = wheels(b, k.offset.blue_delta, k.lift.blue_delta, k.gamma.blue_delta, k.gain.blue_delta);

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

static WheelBiasParams wheel_params(const ColorGradeWheelEntry& wheel, int64_t frame_number) {
	// The wheel's colour pushes the channels apart; its brightness moves all three together.
	const QColor color = wheel.GetColor(frame_number);
	const float cr = color.redF(), cg = color.greenF(), cb = color.blueF();
	const float avg = (cr + cg + cb) / 3.0f;
	const float amount = wheel.GetAmount(frame_number) * 1.5f;
	const float luma = wheel.GetLuma(frame_number) * 0.5f;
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
		const float alpha_scale = static_cast<float>(A);
		pixels[idx + 0] = static_cast<unsigned char>(clampByte(R * alpha_scale));
		pixels[idx + 1] = static_cast<unsigned char>(clampByte(G * alpha_scale));
		pixels[idx + 2] = static_cast<unsigned char>(clampByte(B * alpha_scale));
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
