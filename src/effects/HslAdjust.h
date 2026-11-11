/**
 * @file
 * @brief Header file for HslAdjust effect class
 *
 * @ref License
 */

// Copyright (c) 2008-2026 OpenShot Studios, LLC
//
// SPDX-License-Identifier: LGPL-3.0-or-later

#ifndef OPENSHOT_HSL_ADJUST_EFFECT_H
#define OPENSHOT_HSL_ADJUST_EFFECT_H

#include "../EffectBase.h"

#include "../Frame.h"
#include "../Json.h"
#include "../KeyFrame.h"

#include <array>
#include <memory>
#include <string>

namespace openshot
{
	/**
	 * @brief Change the hue, saturation and luminance of one color range at a time (red, orange, yellow, green,
	 * aqua, blue, purple, magenta), like the HSL panel of most color-grading tools.
	 *
	 * Each range reaches about 45 degrees to either side of its center on the color wheel and fades out smoothly, so
	 * neighbouring ranges blend. Grays are left alone. All values run from -1 to 1 and can be animated.
	 */
	class HslAdjust : public EffectBase
	{
	private:
		void init_effect_details();

	public:
		static constexpr int RANGES = 8;

		std::array<Keyframe, RANGES> hue;         ///< Turn the range's color (-1..1 = +/- 30 degrees)
		std::array<Keyframe, RANGES> saturation;  ///< Weaker (-1) or stronger (+1) color in the range
		std::array<Keyframe, RANGES> luminance;   ///< Darker (-1) or lighter (+1) colors in the range

		/// Default constructor: every range neutral
		HslAdjust();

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
