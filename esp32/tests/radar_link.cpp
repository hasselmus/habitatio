#include "../packages/radar_link.h"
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
  int reject = -1;
  auto send = [&](int channel, const char *payload, int qos, bool retain) {
    if (channel == reject) return false;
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
  std::cout << "RadarLink tests passed\n";
}
