#include "../packages/lux_link.h"
#include <cassert>
#include <iostream>
#include <string>
#include <vector>
using habitatio_esp32::LuxLink;
struct Message {
  int channel; std::string payload; int qos; bool retain;
};
int main() {
  // Same results as habitatio/light.py, which reads counts at 1/8 gain and 100 ms.
  // ESPHome reports 0.4608 lx per count at that setting.
  auto near = [](double value, double expected) {
    return std::fabs(value - expected) <= expected * 1e-4;
  };
  assert(near(LuxLink::convert(100 * 0.4608f), 53.76));
  assert(near(LuxLink::convert(1000 * 0.4608f), 561.0));
  assert(LuxLink::convert(0) == 0.0001f);
  assert(LuxLink::convert(150000) == 100000.0f);

  LuxLink link;
  std::vector<Message> messages;
  int reject = -1;
  auto send = [&](int channel, const char *payload, int qos, bool retain) {
    if (channel == reject) return false;
    messages.push_back({channel, payload, qos, retain});
    return true;
  };
  auto tick = [&](uint32_t t, bool connected = true) { link.poll(t, connected, send); };

  // Clears an old retained availability; no invented reading.
  tick(0); tick(100000);
  assert(messages.size() == 1 && messages[0].payload == "offline" && messages[0].retain);
  messages.clear();
  link.feed(NAN, 100000); tick(100000);
  assert(messages.empty());

  // Reading first, then online.
  link.feed(6, 100000); tick(100000);
  assert(messages.size() == 2 && messages[0].payload == "7.0000" && messages[0].qos == 1);
  assert(!messages[0].retain && messages[1].payload == "online" && messages[1].retain);
  messages.clear();

  // Unchanged: heartbeat only. Changed: at once.
  link.feed(6, 105000); tick(105000); tick(114999);
  assert(messages.empty());
  tick(115000);
  assert(messages.size() == 1 && messages[0].channel == 0);
  link.feed(12, 116000); tick(116000);
  assert(messages.size() == 2 && messages[1].payload == "14.0000");
  messages.clear();

  // A silent sensor goes offline once and recovers.
  tick(145999);
  assert(messages.empty() || messages.back().channel == 0);
  messages.clear(); tick(146000); tick(200000);
  assert(messages.size() == 1 && messages[0].payload == "offline");
  messages.clear(); link.feed(12, 200000); tick(200000);
  assert(messages.size() == 2 && messages[1].payload == "online");

  // Reconnect repeats everything; online never precedes a reading.
  messages.clear(); tick(201000, false); tick(202000);
  assert(messages.size() == 3 && messages[0].payload == "offline" && messages[2].payload == "online");
  tick(203000, false); messages.clear(); reject = 0; tick(204000);
  assert(messages.size() == 1 && messages[0].payload == "offline");
  reject = -1; tick(204250);
  assert(messages.size() == 3 && messages[1].channel == 0 && messages[2].payload == "online");

  // Freshness across the millis wrap.
  LuxLink wrap;
  wrap.feed(6, 0xfffffff0u); messages.clear();
  wrap.poll(5, true, send);
  assert(messages.size() == 3);
  std::cout << "lux_link tests passed\n";
}
