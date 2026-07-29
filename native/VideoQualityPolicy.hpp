#pragma once

#include <algorithm>
#include <cstdint>

namespace lanremote::video {

constexpr std::uint32_t kMinimumAdaptiveFps = 15;

enum class VideoQualityMode : std::uint8_t {
    Clear,
    Balanced,
    Smooth,
};

struct VideoQualityProfile {
    std::uint32_t max_width;
    std::uint32_t max_height;
    std::uint32_t bitrate;
    std::uint32_t quality_vs_speed;
};

// Quality is independent from the selected FPS ceiling. When a device cannot
// sustain both, the sender lowers the real FPS and preserves this resolution,
// bitrate and encoder quality budget.
constexpr VideoQualityProfile QualityProfileForMode(const VideoQualityMode mode) {
    if (mode == VideoQualityMode::Smooth) return {1600, 900, 32'000'000, 58};
    if (mode == VideoQualityMode::Balanced) return {1920, 1080, 56'000'000, 78};
    return {2560, 1440, 80'000'000, 92};
}

constexpr std::uint32_t DefaultBitrateForQuality(const VideoQualityMode mode) {
    return QualityProfileForMode(mode).bitrate;
}

constexpr std::uint32_t EncoderQualityVsSpeedForQuality(const VideoQualityMode mode) {
    return QualityProfileForMode(mode).quality_vs_speed;
}

// The selected FPS is only a ceiling. A 60 Hz receiver can legitimately ask a
// 120 FPS session to deliver fewer frames, but that is not network congestion
// and must not silently reduce the selected quality tier's bitrate.
// Keep the configured quality budget while FPS adapts; the sender queue still
// drops stale frames, so latency stays bounded on a slower LAN.
constexpr std::uint32_t AdaptiveBitrateForFps(
    const std::uint32_t configured_bitrate,
    const std::uint32_t configured_fps,
    const std::uint32_t requested_fps) {
    static_cast<void>(configured_fps);
    static_cast<void>(requested_fps);
    return configured_bitrate;
}

}  // namespace lanremote::video
