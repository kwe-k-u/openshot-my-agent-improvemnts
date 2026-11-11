/**
 * @file
 * @brief Source file for Vignette effect class
 *
 * @ref License
 */

// Copyright (c) 2008-2026 OpenShot Studios, LLC
//
// SPDX-License-Identifier: LGPL-3.0-or-later

#include "Vignette.h"
#include "Exceptions.h"

#include <algorithm>
#include <cmath>

using namespace openshot;

Vignette::Vignette() : amount(0.0), size(0.5), softness(0.5), roundness(0.5), center_x(0.5), center_y(0.5) {
	init_effect_details();
}

void Vignette::init_effect_details()
{
	InitEffectInfo();
	info.class_name = "Vignette";
	info.name = "Vignette";
	info.description = "Darken or lighten the edges of the picture.";
	info.has_audio = false;
	info.has_video = true;
}

std::shared_ptr<openshot::Frame> Vignette::GetFrame(std::shared_ptr<openshot::Frame> frame, int64_t frame_number)
{
	std::shared_ptr<QImage> frame_image = frame->GetImage();
	if (!frame_image || frame_image->isNull())
		return frame;

	const float strength = static_cast<float>(amount.GetValue(frame_number));
	if (std::fabs(strength) < 1e-4f)
		return frame;
	const float inner = std::max(0.f, std::min(1.f, static_cast<float>(size.GetValue(frame_number)))) * 1.2f;
	const float outer = inner + std::max(0.f, std::min(1.f, static_cast<float>(softness.GetValue(frame_number)))) * 1.2f + 0.01f;
	const float round_amount = std::max(0.f, std::min(1.f, static_cast<float>(roundness.GetValue(frame_number))));
	const int width = frame_image->width(), height = frame_image->height();
	const float cx = static_cast<float>(center_x.GetValue(frame_number)) * width;
	const float cy = static_cast<float>(center_y.GetValue(frame_number)) * height;
	const float half_w = width * 0.5f, half_h = height * 0.5f, half_max = std::max(width, height) * 0.5f;
	const float scale_x = half_w * (1.f - round_amount) + half_max * round_amount;
	const float scale_y = half_h * (1.f - round_amount) + half_max * round_amount;
	unsigned char* pixels = reinterpret_cast<unsigned char*>(frame_image->bits());

	#pragma omp parallel for
	for (int y = 0; y < height; ++y)
	{
		const float dy = (y - cy) / scale_y;
		for (int x = 0; x < width; ++x)
		{
			const float dx = (x - cx) / scale_x;
			const float d = std::sqrt(dx * dx + dy * dy);
			float t = (d - inner) / (outer - inner);
			t = t < 0.f ? 0.f : (t > 1.f ? 1.f : t);
			t = t * t * (3.f - 2.f * t);
			if (t <= 0.f)
				continue;
			unsigned char* p = pixels + (y * width + x) * 4;
			if (strength > 0.f) {
				const float factor = 1.f - strength * t;
				p[0] = static_cast<unsigned char>(p[0] * factor);
				p[1] = static_cast<unsigned char>(p[1] * factor);
				p[2] = static_cast<unsigned char>(p[2] * factor);
			} else {
				const float lift = -strength * t;
				p[0] = static_cast<unsigned char>(p[0] + (p[3] - p[0]) * lift);
				p[1] = static_cast<unsigned char>(p[1] + (p[3] - p[1]) * lift);
				p[2] = static_cast<unsigned char>(p[2] + (p[3] - p[2]) * lift);
			}
		}
	}
	return frame;
}

std::string Vignette::Json() const {
	return JsonValue().toStyledString();
}

Json::Value Vignette::JsonValue() const {
	Json::Value root = EffectBase::JsonValue();
	root["type"] = info.class_name;
	root["amount"] = amount.JsonValue();
	root["size"] = size.JsonValue();
	root["softness"] = softness.JsonValue();
	root["roundness"] = roundness.JsonValue();
	root["center_x"] = center_x.JsonValue();
	root["center_y"] = center_y.JsonValue();
	return root;
}

void Vignette::SetJson(const std::string value) {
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

void Vignette::SetJsonValue(const Json::Value root) {
	EffectBase::SetJsonValue(root);
	if (!root["amount"].isNull()) amount.SetJsonValue(root["amount"]);
	if (!root["size"].isNull()) size.SetJsonValue(root["size"]);
	if (!root["softness"].isNull()) softness.SetJsonValue(root["softness"]);
	if (!root["roundness"].isNull()) roundness.SetJsonValue(root["roundness"]);
	if (!root["center_x"].isNull()) center_x.SetJsonValue(root["center_x"]);
	if (!root["center_y"].isNull()) center_y.SetJsonValue(root["center_y"]);
}

std::string Vignette::PropertiesJSON(int64_t requested_frame) const {
	Json::Value root = BasePropertiesJSON(requested_frame);
	root["amount"] = add_property_json("Amount", amount.GetValue(requested_frame), "float", "", &amount, -1.0, 1.0, false, requested_frame);
	root["size"] = add_property_json("Size", size.GetValue(requested_frame), "float", "", &size, 0.0, 1.0, false, requested_frame);
	root["softness"] = add_property_json("Softness", softness.GetValue(requested_frame), "float", "", &softness, 0.0, 1.0, false, requested_frame);
	root["roundness"] = add_property_json("Roundness", roundness.GetValue(requested_frame), "float", "", &roundness, 0.0, 1.0, false, requested_frame);
	root["center_x"] = add_property_json("Center X", center_x.GetValue(requested_frame), "float", "", &center_x, 0.0, 1.0, false, requested_frame);
	root["center_y"] = add_property_json("Center Y", center_y.GetValue(requested_frame), "float", "", &center_y, 0.0, 1.0, false, requested_frame);
	return root.toStyledString();
}
