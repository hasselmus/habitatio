#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>

namespace habitatio_esp32 {

// Same frame rules as Habitatio's Python ReportDecoder. Observe actual UART
// reports, not change-filtered ESPHome binary/numeric sensor callbacks.
class RadarLink {
 public:
  enum class Light : uint8_t { OFF, VACANT, STILL, MOVING, NO_RADAR, NO_MQTT, CALIBRATING };

  static constexpr uint32_t heartbeat_ms = 15000;
  static constexpr uint32_t radar_timeout_ms = 5000;
  static constexpr uint32_t detail_ms = 1000;
  static constexpr uint32_t moving_hold_ms = 2000;
  static constexpr uint32_t restart_first_ms = 60000;
  static constexpr uint32_t restart_max_ms = 960000;

  void feed(const uint8_t *bytes, size_t count, uint32_t now) {
    for (size_t i = 0; i < count; ++i) {
      buffer_[used_++] = bytes[i];
      parse(now);
    }
  }

  bool fresh(uint32_t now) {
    // Latch expiry so a long outage cannot become valid again on millis wrap.
    if (valid_ && uint32_t(now - last_frame_) >= radar_timeout_ms) valid_ = false;
    return valid_;
  }

  // True when a silent radar should be restarted: after one minute without any
  // well-formed report, then at doubling intervals up to 16 minutes. Calibration
  // reports count as activity, so a calibrating radar is never interrupted.
  bool restart_due(uint32_t now) {
    if (!watching_) {
      watching_ = true;  // Allow a full wait from the first check after boot.
      quiet_since_ = now;
    }
    if (uint32_t(now - quiet_since_) < restart_wait_) return false;
    quiet_since_ = now;
    restart_wait_ = restart_wait_ < restart_max_ms / 2 ? restart_wait_ * 2 : restart_max_ms;
    return true;
  }

  // Reset only MQTT publication bookkeeping; UART reception continues.
  void disconnected() {
    announced_ = false;
    sent_state_ = false;
    health_sent_ = false;
    detail_sent_ = false;
    online_ = false;
  }

  // Publish callback (channel, payload, qos, retain), true on accepted send.
  // Channel 0 = state, 1 = availability, 2 = node diagnostics, 3 = radar details.
  template<class Publish>
  void poll(uint32_t now, bool connected, Publish send) {
    const bool live = fresh(now);
    if (!connected) {
      disconnected();
      return;
    }
    // Clear old retained availability on EVERY MQTT connection.
    if (!announced_) {
      if (!send(1, "offline", 1, true)) return;
      announced_ = true;
    }
    if (!live) {
      if (online_ && send(1, "offline", 1, true)) {
        online_ = false;
        sent_state_ = false;
      }
    } else {
      const uint8_t target = held_target(now);
      const bool changed = !sent_state_ || target != sent_target_;
      if (changed || !online_ || uint32_t(now - last_state_) >= heartbeat_ms) {
        const char *body = target == 0 ? "{\"occupied\":false,\"moving\":false}" :
            (target & 1) ? "{\"occupied\":true,\"moving\":true}" :
            "{\"occupied\":true,\"moving\":false}";
        if (send(0, body, 1, false)) {
          sent_target_ = target;
          sent_state_ = true;
          last_state_ = now;
          if (!online_) online_ = send(1, "online", 1, true);
        }
      }
    }
    // This heartbeat distinguishes a live ESP with a failed radar from a
    // stopped or disconnected ESP. Never publish a made-up occupancy reading.
    if (!health_sent_ || live != health_valid_ ||
        uint32_t(now - last_health_) >= heartbeat_ms) {
      if (send(2, live ? "{\"radar_valid\":true}" : "{\"radar_valid\":false}", 0, false)) {
        health_sent_ = true;
        health_valid_ = live;
        last_health_ = now;
      }
    }
    // Snapshot of the newest report, for tuning. Lost messages do not matter.
    if (live && (!detail_sent_ || uint32_t(now - last_detail_) >= detail_ms)) {
      char body[detail_size_];
      format_detail(body);
      if (send(3, body, 0, false)) {
        detail_sent_ = true;
        last_detail_ = now;
      }
    }
  }

  // What the status LED should show. Faults win over readings.
  Light light(uint32_t now, bool connected, bool calibrating, bool enabled) {
    if (!enabled) return Light::OFF;
    if (calibrating) return Light::CALIBRATING;
    if (!fresh(now)) return Light::NO_RADAR;
    if (!connected) return Light::NO_MQTT;
    const uint8_t target = held_target(now);
    if (target == 0) return Light::VACANT;
    return (target & 1) ? Light::MOVING : Light::STILL;
  }

 private:
  static constexpr uint8_t header_[4] = {0xf4, 0xf3, 0xf2, 0xf1};
  static constexpr uint8_t footer_[4] = {0xf8, 0xf7, 0xf6, 0xf5};
  static constexpr size_t gates_ = 9;
  static constexpr size_t detail_size_ = 384;
  std::array<uint8_t, 74> buffer_{};
  // Newest valid report from the target status onwards, without its end marker.
  std::array<uint8_t, 30> report_{};
  bool detailed_ = false, detail_sent_ = false;
  uint32_t last_detail_ = 0;
  bool moving_ = false;
  uint32_t last_moving_ = 0;
  size_t used_ = 0;
  bool valid_ = false, announced_ = false, online_ = false;
  bool sent_state_ = false, health_sent_ = false, health_valid_ = false;
  uint8_t target_ = 0, sent_target_ = 0;
  uint32_t last_frame_ = 0, last_state_ = 0, last_health_ = 0;
  bool watching_ = false;
  uint32_t quiet_since_ = 0, restart_wait_ = restart_first_ms;

  // Keeps movement true for a moment, so a signal near the radar's threshold does
  // not toggle it. A vacant report is never held back. Latched like fresh().
  uint8_t held_target(uint32_t now) {
    if (target_ == 0 || uint32_t(now - last_moving_) >= moving_hold_ms) moving_ = false;
    return moving_ ? 1 : target_;  // 1 also stands for moving and still together.
  }
  unsigned word(size_t at) const { return report_[at] | (unsigned(report_[at + 1]) << 8); }
  void format_detail(char (&out)[detail_size_]) const {
    int n = std::snprintf(out, sizeof(out),
        "{\"moving\":%s,\"moving_cm\":%u,\"moving_signal\":%u,"
        "\"still\":%s,\"still_cm\":%u,\"still_signal\":%u,\"detection_cm\":%u",
        (report_[0] & 1) ? "true" : "false", word(1), unsigned(report_[3]),
        (report_[0] & 2) ? "true" : "false", word(4), unsigned(report_[6]), word(7));
    if (detailed_) {
      const char *names[] = {"moving_gates", "still_gates"};
      for (size_t kind = 0; kind < 2; ++kind) {
        n += std::snprintf(out + n, sizeof(out) - n, ",\"%s\":[", names[kind]);
        for (size_t gate = 0; gate < gates_; ++gate) {
          n += std::snprintf(out + n, sizeof(out) - n, gate ? ",%u" : "%u",
                             unsigned(report_[11 + kind * gates_ + gate]));
        }
        n += std::snprintf(out + n, sizeof(out) - n, "]");
      }
      n += std::snprintf(out + n, sizeof(out) - n, ",\"light\":%u", unsigned(report_[29]));
    }
    std::snprintf(out + n, sizeof(out) - n, "}");
  }

  void discard(size_t n) {
    used_ -= n;
    std::memmove(buffer_.data(), buffer_.data() + n, used_);
  }
  void parse(uint32_t now) {
    while (used_ >= 4) {
      if (std::memcmp(buffer_.data(), header_, 4) != 0) {
        discard(1);
        continue;
      }
      if (used_ < 6) return;
      const size_t length = buffer_[4] | (size_t(buffer_[5]) << 8);
      if (length < 13 || length > 64) { discard(1); continue; }
      const size_t end = 6 + length;
      if (used_ < end + 4) return;
      if (std::memcmp(buffer_.data() + end, footer_, 4) != 0) {
        discard(1);
        continue;
      }
      const bool basic = buffer_[6] == 2 && length == 13;
      const bool engineering = buffer_[6] == 1 && length > 13;
      if ((basic || engineering) && buffer_[7] == 0xaa &&
          buffer_[end - 2] == 0x55 && buffer_[end - 1] == 0) {
        watching_ = true;
        quiet_since_ = now;
        restart_wait_ = restart_first_ms;
        // Other status codes include calibration. They give no occupancy reading.
        if (buffer_[8] <= 3) {
          target_ = buffer_[8];
          if (target_ & 1) {
            moving_ = true;
            last_moving_ = now;
          }
          detailed_ = engineering && length >= 35;
          std::memcpy(report_.data(), buffer_.data() + 8, detailed_ ? 30 : 9);
          last_frame_ = now;
          valid_ = true;
        }
      }
      discard(end + 4);
    }
  }
};

inline RadarLink radar;
}  // namespace habitatio_esp32
