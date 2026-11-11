/**
 * @file
 * @brief Header file for Vignette effect class
 *
 * @ref License
 */

// Copyright (c) 2008-2026 OpenShot Studios, LLC
//
// SPDX-License-Identifier: LGPL-3.0-or-later

#ifndef OPENSHOT_VIGNETTE_EFFECT_H
#define OPENSHOT_VIGNETTE_EFFECT_H

#include "../EffectBase.h"

#include "../Frame.h"
#include "../Json.h"
#include "../KeyFrame.h"

#include <memory>
#include <string>

namespace openshot
{
	/**
	 * @brief Darken (or lighten) the edges of the picture to draw the eye to the middle.
	 */
	class Vignette : public EffectBase
	{
	private:
		void init_effect_details();

	public:
		Keyframe amount;       ///< -1 (light edges) .. 1 (dark edges)
		Keyframe size;         ///< How far from the center the effect begins (0 = right in the middle, 1 = the corners)
		Keyframe softness;     ///< How gradual the fall-off is
		Keyframe roundness;    ///< 0 follows the frame's proportions, 1 is a true circle
		Keyframe center_x;     ///< 0..1 across the frame
		Keyframe center_y;     ///< 0..1 down the frame

		Vignette();

		std::shared_ptr<openshot::Frame> GetFrame(int64_t frame_number) override { return GetFrame(std::make_shared<openshot::Frame>(), frame_number); }
		std::shared_ptr<openshot::Frame> GetFrame(std::shared_ptr<openshot::Frame> frame, int64_t frame_number) override;

		std::string Json() const override;
		void SetJson(const std::string value) override;
		Json::Value JsonValue() const override;
		void SetJsonValue(const Json::Value root) override;
		std::string PropertiesJSON(int64_t requested_frame) const override;
	};
}

#endif
