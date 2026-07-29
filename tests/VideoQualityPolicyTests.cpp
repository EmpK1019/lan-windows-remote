#include <cstdint>
#include <iostream>

#include "../native/VideoQualityPolicy.hpp"

int main() {
    using lanremote::video::AdaptiveBitrateForFps;
    using lanremote::video::EncoderQualityVsSpeedForQuality;
    using lanremote::video::QualityProfileForMode;
    using lanremote::video::VideoQualityMode;

    constexpr auto clear = QualityProfileForMode(VideoQualityMode::Clear);
    constexpr auto balanced = QualityProfileForMode(VideoQualityMode::Balanced);
    constexpr auto smooth = QualityProfileForMode(VideoQualityMode::Smooth);

    static_assert(clear.max_width == 2560 && clear.max_height == 1440);
    static_assert(clear.bitrate == 80'000'000 && clear.quality_vs_speed == 92);
    static_assert(balanced.max_width == 1920 && balanced.max_height == 1080);
    static_assert(balanced.bitrate == 56'000'000 && balanced.quality_vs_speed == 78);
    static_assert(smooth.max_width == 1600 && smooth.max_height == 900);
    static_assert(smooth.bitrate == 32'000'000 && smooth.quality_vs_speed == 58);
    static_assert(EncoderQualityVsSpeedForQuality(VideoQualityMode::Clear) == 92);
    static_assert(EncoderQualityVsSpeedForQuality(VideoQualityMode::Balanced) == 78);
    static_assert(EncoderQualityVsSpeedForQuality(VideoQualityMode::Smooth) == 58);

    static_assert(AdaptiveBitrateForFps(clear.bitrate, 120, 90) == clear.bitrate);
    static_assert(AdaptiveBitrateForFps(clear.bitrate, 120, 60) == clear.bitrate);
    static_assert(AdaptiveBitrateForFps(balanced.bitrate, 60, 30) == balanced.bitrate);
    static_assert(AdaptiveBitrateForFps(smooth.bitrate, 30, 1) == smooth.bitrate);
    static_assert(AdaptiveBitrateForFps(smooth.bitrate, 30, 120) == smooth.bitrate);

    std::cout << "video quality policy tests passed" << std::endl;
    return 0;
}
