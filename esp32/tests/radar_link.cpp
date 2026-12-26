#include "../packages/radar_link.h"
#include <algorithm>
#include <cassert>
#include <string>
#include <vector>
#include <iostream>
using habitatio_esp32::RadarLink;
struct Message {
  int channel; std::string payload; int qos; bool retain;
};
int main() {
  RadarLink link;
  std::vector<Message> messages;
  std::vector<std::string> details;  // Kept apart from the presence messages.
  int reject = -1;
  auto send = [&](int channel, const char *payload, int qos, bool retain) {
    if (channel == reject) return false;
    if (channel == 3) {
      assert(qos == 0 && !retain);
      details.push_back(payload);
      return true;
    }
    messages.push_back({channel, payload, qos, retain});
    return true;
  };
  auto tick = [&](uint32_t t, bool connected = true) { link.poll(t, connected, send); };
  auto frame = [](uint8_t status, bool engineering = false) {
    std::vector<uint8_t> v{0xf4,0xf3,0xf2,0xf1, uint8_t(engineering ? 35 : 13),0,
      uint8_t(engineering ? 1 : 2),0xaa,status};
    v.resize(engineering ? 39 : 17);
    v.insert(v.end(), {0x55,0,0xf8,0xf7,0xf6,0xf5});
    return v;
  };
  auto feed = [&](uint32_t t, uint8_t state, bool eng=false) {
    auto v=frame(state,eng); link.feed(v.data(), v.size(), t);
  };
  tick(0); assert(messages.size()==2 && messages[0].payload=="offline" && messages[0].retain);
  assert(messages[1].payload=="{\"radar_valid\":false}");
  messages.clear();
  auto v=frame(2); link.feed(v.data(),6,100); tick(100);
  assert(messages.empty());
  link.feed(v.data()+6,v.size()-6,200); tick(200);
  assert(messages.size()==3 && messages[0].payload=="{\"occupied\":true,\"moving\":false}");
  assert(!messages[0].retain && messages[0].qos==1 && messages[1].payload=="online");
  messages.clear();
  for(uint32_t t=1000;t<=15000;t+=1000) { feed(t,2); tick(t); }
  assert(messages.empty()); // identical frames refresh freshness even without state changes
  feed(15200,2); tick(15200);
  assert(messages.size()==2 && messages[0].channel==0);
  messages.clear(); feed(15300,3,true); tick(15300);
  assert(messages.size()==1 && messages[0].payload=="{\"occupied\":true,\"moving\":true}");
  messages.clear(); feed(15400,0); tick(15400);
  assert(messages.size()==1 && messages[0].payload=="{\"occupied\":false,\"moving\":false}");
  messages.clear();
  feed(19000,4); // calibration is not a valid reading
  auto bad=frame(0); bad.back()=0; link.feed(bad.data(),bad.size(),20000);
  tick(20400);
  assert(messages.size()==2 && messages[0].payload=="offline" && messages[1].payload=="{\"radar_valid\":false}");
  messages.clear(); feed(21000,1); reject=0; tick(21000);
  assert(messages.size()==1 && messages[0].channel==2); // cannot announce online before state
  reject=-1; messages.clear(); tick(21050);
  assert(messages.size()==2 && messages[1].payload=="online");
  tick(22000,false); messages.clear(); feed(22001,2); tick(22002);
  assert(messages.size()==4 && messages[0].payload=="offline" && messages[2].payload=="online");
  // No spurious vacancy or stale online after loss / millis rollover.
  tick(30000,false); messages.clear(); tick(30001);
  assert(messages.size()==2 && messages[0].payload=="offline");
  RadarLink rollover; auto r=frame(1); rollover.feed(r.data(),r.size(),0xffffff00u);
  assert(rollover.fresh(0x00000100u)); assert(!rollover.fresh(0x00002000u));
  assert(!rollover.fresh(0xffffff00u));
  // Garbage, commands and wrong footer do not stop resynchronization.
  RadarLink resync; uint8_t garbage[]={0,0xf4,0xf3,0xf2};
  resync.feed(garbage,sizeof(garbage),10);
  resync.feed(bad.data(),bad.size(),20);
  resync.feed(r.data(),r.size(),30); assert(resync.fresh(30));
  RadarLink combined;
  auto both = frame(0);
  auto next = frame(3, true);
  both.insert(both.end(), next.begin(), next.end());
  combined.feed(both.data(), both.size(), 100);
  messages.clear();
  combined.poll(100, true, send);
  assert(messages.size()==4 && messages[1].payload=="{\"occupied\":true,\"moving\":true}");
  // A silent radar is restarted after 60 s, then at doubling intervals to 16 min.
  RadarLink silent;
  uint32_t at = 5000000;  // The first check starts the wait, whatever the clock.
  assert(!silent.restart_due(at));
  for (uint32_t wait : {60000u, 120000u, 240000u, 480000u, 960000u, 960000u}) {
    assert(!silent.restart_due(at + wait - 1));
    at += wait;
    assert(silent.restart_due(at));
    assert(!silent.restart_due(at));
  }
  // Any well-formed report resets the wait, including calibration status 4.
  auto calibration = frame(4);
  silent.feed(calibration.data(), calibration.size(), at + 1000);
  assert(!silent.fresh(at + 1000));
  assert(!silent.restart_due(at + 60999));
  assert(silent.restart_due(at + 61000));
  // Corrupt reports are not activity; the timer survives millis rollover.
  RadarLink wrap;
  wrap.feed(r.data(), r.size(), 0xffffff00u);
  wrap.feed(bad.data(), bad.size(), 0x00000100u);
  assert(!wrap.restart_due(0xffffff00u + 59999u));
  assert(wrap.restart_due(0xffffff00u + 60000u));
  // Radar details: at most one per second, immediately after a reconnect.
  RadarLink detail;
  auto report = frame(3);
  const uint8_t values[] = {0x2c, 0x01, 60, 0xf4, 0x01, 45, 0x90, 0x01};
  std::copy(std::begin(values), std::end(values), report.begin() + 9);
  details.clear();
  detail.poll(0, true, send);
  assert(details.empty());  // No made-up values before the first report.
  detail.feed(report.data(), report.size(), 100);
  detail.poll(100, true, send);
  detail.poll(1099, true, send);
  const std::string basic = "{\"moving\":true,\"moving_cm\":300,\"moving_signal\":60,"
      "\"still\":true,\"still_cm\":500,\"still_signal\":45,\"detection_cm\":400";
  assert(details.size() == 1 && details[0] == basic + "}");
  detail.poll(1100, true, send);
  assert(details.size() == 2);
  detail.poll(1150, false, send);
  detail.poll(1200, true, send);
  assert(details.size() == 3);
  // Gate details carry nine signals of each kind; the largest message must fit.
  auto gates = frame(3, true);
  std::copy(std::begin(values), std::end(values), gates.begin() + 9);
  for (int i = 0; i < 9; ++i) { gates[19 + i] = 10 + i; gates[28 + i] = 20 + i; }
  gates[37] = 128;
  detail.feed(gates.data(), gates.size(), 2000);
  detail.poll(2200, true, send);
  assert(details.back() == basic + ",\"moving_gates\":[10,11,12,13,14,15,16,17,18],"
      "\"still_gates\":[20,21,22,23,24,25,26,27,28],\"light\":128}");
  std::fill(gates.begin() + 9, gates.begin() + 39, 0xff);
  detail.feed(gates.data(), gates.size(), 3000);
  detail.poll(3200, true, send);
  assert(details.back().substr(details.back().size() - 13) == ",\"light\":255}");
  detail.feed(report.data(), report.size(), 4000);  // Back to basic reports.
  detail.poll(4200, true, send);
  assert(details.back() == basic + "}");
  const size_t sent = details.size();
  detail.poll(9100, true, send);  // Radar silent: no stale details.
  assert(details.size() == sent);
  // Movement stays true for 2 s after the last moving report; vacancy is immediate.
  RadarLink hold;
  const std::string moving = "{\"occupied\":true,\"moving\":true}";
  const std::string still = "{\"occupied\":true,\"moving\":false}";
  auto hold_feed = [&](uint32_t t, uint8_t status) {
    auto f = frame(status);
    hold.feed(f.data(), f.size(), t);
    messages.clear();
    hold.poll(t, true, send);
  };
  const uint32_t start = 0xfffffc00u;  // Crosses the millis rollover.
  hold_feed(start, 1);
  assert(messages[1].payload == moving);
  for (uint32_t t = 100; t <= 1500; t += 100) {  // Toggling reports: no messages.
    hold_feed(start + t, t % 200 ? 2 : 3);
    assert(messages.empty());
  }
  hold_feed(start + 3399, 2);  // Last movement was at 1400.
  assert(messages.empty());
  assert(hold.light(start + 3399, true, false, true) == RadarLink::Light::MOVING);
  hold_feed(start + 3400, 2);
  assert(messages.size() == 1 && messages[0].payload == still);
  assert(hold.light(start + 3400, true, false, true) == RadarLink::Light::STILL);
  hold_feed(start + 3500, 3);
  assert(messages.size() == 1 && messages[0].payload == moving);
  hold_feed(start + 3600, 0);
  assert(messages.size() == 1 && messages[0].payload == "{\"occupied\":false,\"moving\":false}");
  hold_feed(start + 3700, 2);  // The hold does not survive vacancy.
  assert(messages.size() == 1 && messages[0].payload == still);
  // Status LED: off, calibrating, faults, then readings.
  using Light = RadarLink::Light;
  RadarLink led;
  assert(led.light(0, true, false, true) == Light::NO_RADAR);
  auto show = [&](uint8_t status) {
    auto f = frame(status);
    led.feed(f.data(), f.size(), 100);
    return led.light(100, true, false, true);
  };
  assert(show(0) == Light::VACANT && show(2) == Light::STILL);
  assert(show(1) == Light::MOVING && show(3) == Light::MOVING);
  assert(led.light(100, false, false, true) == Light::NO_MQTT);
  assert(led.light(100, true, true, true) == Light::CALIBRATING);
  assert(led.light(100, true, true, false) == Light::OFF);
  assert(led.light(5100, true, false, true) == Light::NO_RADAR);
  std::cout << "RadarLink tests passed\n";
}
