/**
 * @file
 * @brief Source file for HslAdjust effect class
 *
 * @ref License
 */

// Copyright (c) 2008-2026 OpenShot Studios, LLC
//
// SPDX-License-Identifier: LGPL-3.0-or-later

#include "HslAdjust.h"
#include "Exceptions.h"

#include <algorithm>
#include <cmath>

using namespace openshot;

namespace {
	const char* const RANGE_NAMES[HslAdjust::RANGES] = {"red", "orange", "yellow", "green", "aqua", "blue", "purple", "magenta"};
	const char* const RANGE_TITLES[HslAdjust::RANGES] = {"Red", "Orange", "Yellow", "Green", "Aqua", "Blue", "Purple", "Magenta"};
	const float RANGE_CENTERS[HslAdjust::RANGES] = {0.f, 30.f, 60.f, 120.f, 180.f, 225.f, 270.f, 315.f};
	const float RANGE_REACH = 45.f;       // degrees on either side of a range's center
	const float HUE_SPAN = 30.f;          // degrees a hue value of 1 turns the colors
	const float LUMINANCE_SPAN = 0.3f;

	inline float clamp01(float v) { return v < 0.f ? 0.f : (v > 1.f ? 1.f : v); }

	void rgb_to_hsl(float r, float g, float b, float& h, float& s, float& l) {
		const float mx = std::max(r, std::max(g, b)), mn = std::min(r, std::min(g, b));
		const float d = mx - mn;
		l = (mx + mn) * 0.5f;
		if (d < 1e-6f) { h = 0.f; s = 0.f; return; }
		s = d / (1.f - std::fabs(2.f * l - 1.f) + 1e-6f);
		if (mx == r) h = 60.f * std::fmod((g - b) / d, 6.f);
		else if (mx == g) h = 60.f * ((b - r) / d + 2.f);
		else h = 60.f * ((r - g) / d + 4.f);
		if (h < 0.f) h += 360.f;
	}

	void hsl_to_rgb(float h, float s, float l, float& r, float& g, float& b) {
		const float c = (1.f - std::fabs(2.f * l - 1.f)) * s;
		const float hp = std::fmod(h, 360.f) / 60.f;
		const float x = c * (1.f - std::fabs(std::fmod(hp, 2.f) - 1.f));
		float r1 = 0.f, g1 = 0.f, b1 = 0.f;
		if (hp < 1.f) { r1 = c; g1 = x; }
		else if (hp < 2.f) { r1 = x; g1 = c; }
		else if (hp < 3.f) { g1 = c; b1 = x; }
		else if (hp < 4.f) { g1 = x; b1 = c; }
		else if (hp < 5.f) { r1 = x; b1 = c; }
		else { r1 = c; b1 = x; }
		const float m = l - c * 0.5f;
		r = r1 + m; g = g1 + m; b = b1 + m;
	}
}

HslAdjust::HslAdjust() {
	for (int i = 0; i < RANGES; ++i) {
		hue[i] = Keyframe(0.0);
		saturation[i] = Keyframe(0.0);
		luminance[i] = Keyframe(0.0);
	}
	init_effect_details();
}

void HslAdjust::init_effect_details()
{
	InitEffectInfo();
	info.class_name = "HslAdjust";
	info.name = "HSL";
	info.description = "Change the hue, saturation and brightness of one color range at a time.";
	info.has_audio = false;
	info.has_video = true;
}

std::shared_ptr<openshot::Frame> HslAdjust::GetFrame(std::shared_ptr<openshot::Frame> frame, int64_t frame_number)
{
	std::shared_ptr<QImage> frame_image = frame->GetImage();
	if (!frame_image || frame_image->isNull())
		return frame;

	float hue_adjust[RANGES], sat_adjust[RANGES], lum_adjust[RANGES];
	bool neutral = true;
	for (int i = 0; i < RANGES; ++i) {
		hue_adjust[i] = static_cast<float>(hue[i].GetValue(frame_number));
		sat_adjust[i] = static_cast<float>(saturation[i].GetValue(frame_number));
		lum_adjust[i] = static_cast<float>(luminance[i].GetValue(frame_number));
		if (hue_adjust[i] != 0.f || sat_adjust[i] != 0.f || lum_adjust[i] != 0.f)
			neutral = false;
	}
	if (neutral)
		return frame;

	const int pixel_count = frame_image->width() * frame_image->height();
	unsigned char* pixels = reinterpret_cast<unsigned char*>(frame_image->bits());

	#pragma omp parallel for
	for (int pixel = 0; pixel < pixel_count; ++pixel)
	{
		unsigned char* p = pixels + pixel * 4;
		const int A = p[3];
		if (A == 0)
			continue;
		const float alpha = A / 255.f;
		float r = clamp01(p[0] / 255.f / alpha), g = clamp01(p[1] / 255.f / alpha), b = clamp01(p[2] / 255.f / alpha);

		float h, s, l;
		rgb_to_hsl(r, g, b, h, s, l);
		if (s < 0.02f)
			continue;    // grays stay gray

		float hue_delta = 0.f, sat_delta = 0.f, lum_delta = 0.f;
		for (int i = 0; i < RANGES; ++i) {
			float distance = std::fabs(h - RANGE_CENTERS[i]);
			if (distance > 180.f) distance = 360.f - distance;
			float w = 1.f - distance / RANGE_REACH;
			if (w <= 0.f) continue;
			w = w * w * (3.f - 2.f * w);
			hue_delta += w * hue_adjust[i] * HUE_SPAN;
			sat_delta += w * sat_adjust[i];
			lum_delta += w * lum_adjust[i] * LUMINANCE_SPAN;
		}
		const float gate = std::min(1.f, s * 4.f);    // weak colors move less
		h = std::fmod(h + hue_delta * gate + 360.f, 360.f);
		s = clamp01(s * (1.f + std::max(-1.f, std::min(2.f, sat_delta)) * gate));
		l = clamp01(l + lum_delta * gate);
		hsl_to_rgb(h, s, l, r, g, b);

		p[0] = static_cast<unsigned char>(clamp01(r) * alpha * 255.f + 0.5f);
		p[1] = static_cast<unsigned char>(clamp01(g) * alpha * 255.f + 0.5f);
		p[2] = static_cast<unsigned char>(clamp01(b) * alpha * 255.f + 0.5f);
	}
	return frame;
}

std::string HslAdjust::Json() const {
	return JsonValue().toStyledString();
}

Json::Value HslAdjust::JsonValue() const {
	Json::Value root = EffectBase::JsonValue();
	root["type"] = info.class_name;
	for (int i = 0; i < RANGES; ++i) {
		const std::string name = RANGE_NAMES[i];
		root[name + "_hue"] = hue[i].JsonValue();
		root[name + "_saturation"] = saturation[i].JsonValue();
		root[name + "_luminance"] = luminance[i].JsonValue();
	}
	return root;
}

void HslAdjust::SetJson(const std::string value) {
	try
	{
		const Json::Value root = openshot::stringToJson(value);
		SetJsonValue(root);
	}
	catch (const std::exception& e)
	{
		throw InvalidJSON("JSON is invalid (missing keys or invalid data types)");
	}
}

void HslAdjust::SetJsonValue(const Json::Value root) {
	EffectBase::SetJsonValue(root);
	for (int i = 0; i < RANGES; ++i) {
		const std::string name = RANGE_NAMES[i];
		if (!root[name + "_hue"].isNull())
			hue[i].SetJsonValue(root[name + "_hue"]);
		if (!root[name + "_saturation"].isNull())
			saturation[i].SetJsonValue(root[name + "_saturation"]);
		if (!root[name + "_luminance"].isNull())
			luminance[i].SetJsonValue(root[name + "_luminance"]);
	}
}

std::string HslAdjust::PropertiesJSON(int64_t requested_frame) const {
	Json::Value root = BasePropertiesJSON(requested_frame);
	for (int i = 0; i < RANGES; ++i) {
		const std::string name = RANGE_NAMES[i];
		const std::string title = RANGE_TITLES[i];
		root[name + "_hue"] = add_property_json(title + ": Hue", hue[i].GetValue(requested_frame), "float", "", &hue[i], -1.0, 1.0, false, requested_frame);
		root[name + "_saturation"] = add_property_json(title + ": Saturation", saturation[i].GetValue(requested_frame), "float", "", &saturation[i], -1.0, 1.0, false, requested_frame);
		root[name + "_luminance"] = add_property_json(title + ": Luminance", luminance[i].GetValue(requested_frame), "float", "", &luminance[i], -1.0, 1.0, false, requested_frame);
	}
	return root.toStyledString();
}
