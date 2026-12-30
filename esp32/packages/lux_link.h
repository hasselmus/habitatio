#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>

namespace habitatio_esp32 {

// Publishes VEML7700 readings with the same values and topics as habitatio/light.py.
class LuxLink {
 public:
  static constexpr uint32_t heartbeat_ms = 15000;
  // A reading takes up to about 10 s in darkness; allow three.
  static constexpr uint32_t timeout_ms = 30000;

  // ESPHome assumes 0.0036 lx per count at the highest sensitivity. The current
  // Vishay figure, also used on the Raspberry Pi, is 0.0042.
  static float convert(float esphome_lux) {
    float lux = esphome_lux * (0.0042f / 0.0036f);
    if (lux >= 100) {
      lux *= 1.0023f + lux * (8.1488e-5f + lux * (-9.3924e-9f + lux * 6.0135e-13f));
    }
    return std::min(100000.0f, std::max(0.0001f, lux));  // HomeKit's range.
  }

  void feed(float esphome_lux, uint32_t now) {
    if (!std::isfinite(esphome_lux)) return;
    lux_ = convert(esphome_lux);
    last_reading_ = now;
    valid_ = true;
  }

  // Reset only MQTT publication bookkeeping; the sensor keeps running.
  void disconnected() {
    announced_ = false;
    sent_ = false;
    online_ = false;
  }

  // Publish callback (channel, payload, qos, retain), true on accepted send.
  // Channel 0 = lux, 1 = availability.
  template<class Publish>
  void poll(uint32_t now, bool connected, Publish send) {
    // Latch expiry so a long outage cannot become valid again on millis wrap.
    if (valid_ && uint32_t(now - last_reading_) >= timeout_ms) valid_ = false;
    if (!connected) {
      disconnected();
      return;
    }
    if (!announced_) {
      if (!send(1, "offline", 1, true)) return;
      announced_ = true;
    }
    if (!valid_) {
      if (online_ && send(1, "offline", 1, true)) {
        online_ = false;
        sent_ = false;
      }
      return;
    }
    if (sent_ && online_ && lux_ == sent_lux_ && uint32_t(now - last_sent_) < heartbeat_ms) return;
    char body[24];
    std::snprintf(body, sizeof(body), "%.4f", double(lux_));
    if (!send(0, body, 1, false)) return;
    sent_ = true;
    sent_lux_ = lux_;
    last_sent_ = now;
    if (!online_) online_ = send(1, "online", 1, true);
  }

 private:
  bool valid_ = false, announced_ = false, sent_ = false, online_ = false;
  float lux_ = 0, sent_lux_ = 0;
  uint32_t last_reading_ = 0, last_sent_ = 0;
};

inline LuxLink lux;
}  // namespace habitatio_esp32
