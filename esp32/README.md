# Habitatio on ESP32-S3-Zero (N8R8) + LD2410C

A small, always-on UART radar node for the existing Habitatio MQTT broker on a
central Raspberry Pi. It can coexist with the Linux UART/BLE nodes; Homebridge
and MQTTThing require no modification when replacing a node with the same ID.

## Hardware

Use the Waveshare ESP32-S3-Zero **N8R8** (8 MB flash, 8 MB octal PSRAM), not
the N4R2 variant. Use an ordinary regulated 5 V USB supply rated at least 1 A
(2 A preferred) and a data-capable USB-C cable. Mount both boards indoors in a
non-metallic enclosure with the radar antenna facing the room, away from
metal, other boards or wires. Keep the ESP antenna clear, too.

Wire with power OFF. Use the actual pad labels, not physical pin numbers:

| Waveshare pad | LD2410C pin |
| --- | --- |
| 5V (USB VBUS) | VCC |
| GND | GND |
| GP4 / GPIO4 (UART TX) | RX |
| GP5 / GPIO5 (UART RX) | TX |

Leave OUT unused. The radar requires 5 V supply and uses 3.3 V logic. Never
connect 5 V to an ESP32 GPIO or the 3V3 pad. Confirm the 5 V pad is connected
to USB VBUS on your exact board revision before powering the radar this way;
do not feed USB and a second 5 V source simultaneously. For the first USB
flash use only the bare ESP32; attach the radar after disconnecting USB.

UART is 256000 baud, 8N1. If your radar has been configured to another baud
rate, return it to 256000 with HLKRadarTool first. Existing sensitivity and
vacancy settings are not automatically changed. The ESP's Bluetooth radio
is not needed for this wired node; the radar's own Bluetooth can be used
for tuning. The S3 can support BLE in later projects.

Board [documentation](https://docs.waveshare.com/ESP32-S3-Zero),
[ESPHome LD2410 documentation](https://esphome.io/components/sensor/ld2410/).

## Central Pi: first-time setup

Run on the Raspberry Pi 4B (`pi.local`) or the central Pi at another site.
Use 64-bit Raspberry Pi OS. The existing Mosquitto and Homebridge
installations are reused. Do not create a second MQTT broker/password file.

As your normal Pi SSH user (assumed `pi` in the systemd example):

```sh
sudo apt install git python3-venv mosquitto-clients
sudo install -d -o "$USER" -g "$(id -gn)" -m 0750 /opt/habitatio-esphome
cd /opt/habitatio-esphome
git clone -b esp32-s3-radar https://github.com/hasselmus/habitatio.git repo
python3 -m venv venv
venv/bin/pip install 'esphome==2026.12.1'
cd repo/esp32
umask 077
cp kitchen.yaml.example kitchen.yaml
cp secrets.yaml.example secrets.yaml
openssl rand -base64 32
```

If the feature has been merged, the clone can use the default branch instead.
Paste the generated Base64 key into the kitchen_esp_api_key field in
`secrets.yaml`; enter your existing MQTT credentials and 2.4 GHz Wi-Fi
details. Set mqtt_host to the stable LAN address of the central Pi (DHCP
reservation recommended). Use the same key for the encrypted API and OTA;
generate a different key for every additional node. Never commit secrets or
build outputs. Files containing passwords and firmware builds are private.
MQTT port 1883 uses plaintext on the trusted LAN, as does the existing setup;
do not expose it or the OTA/API ports on the internet.

```sh
chmod 600 secrets.yaml
export PATH=/opt/habitatio-esphome/venv/bin:$PATH
esphome config kitchen.yaml
esphome compile kitchen.yaml
```

A first build downloads the compiler and ESP-IDF; subsequent ones use the
cache. It can take several minutes or longer on a Pi 4B. Only build one
node at a time; reduce `esphome.compile_process_limit` to 1 if memory is
tight. Aim to keep the tested ESPHome version pinned until an intentional
upgrade with a test flash.

## Flash and test

USB-connect the bare S3 to the central Pi, holding BOOT while plugging it
in (or hold BOOT, press RESET, release RESET, then release BOOT).
Find the USB serial port:

```sh
ls /dev/ttyACM* /dev/serial/by-id/ 2>/dev/null
esphome run kitchen.yaml --device /dev/ttyACM0
```

Use the actual device path; if permissions fail, add your account to dialout
and log in again. If bootloader flashing succeeds but the device stays in
download mode, disconnect and reconnect normally. Firmware can also be
built on the central Pi and the generated factory image flashed from another
computer if local USB access is inconvenient.

Disconnect, wire the radar, then power up from the USB charger.
The test ID is deliberately **kitchen-esp**, separate from the existing
kitchen Linux node. Verify the topic stream on the Pi (enter the existing
MQTT password when prompted):

```sh
read -rsp 'MQTT password: ' mqtt_password; printf '\n'
mosquitto_sub -h localhost -u habitatio -P "$mqtt_password" -q 1 \
  -t 'presence/kitchen-esp/+' -t 'habitatio/kitchen-esp/#' -v
unset mqtt_password
```

| Topic | Payload / semantics |
| --- | --- |
| presence/kitchen-esp/state | JSON booleans occupied and moving; QoS 1, non-retained |
| presence/kitchen-esp/availability | online or offline; retained, QoS 1 |
| habitatio/kitchen-esp/health | JSON radar_valid boolean every 15 seconds and on validity change; QoS 0, non-retained |
| habitatio/kitchen-esp/rssi | Wi-Fi RSSI in dBm, every 30 seconds |
| habitatio/kitchen-esp/uptime | Seconds since boot, every 30 seconds |
| habitatio/kitchen-esp/log | Warning/error diagnostics |

A state report is sent on a change and at least every 15 seconds while the
radar is valid, plus on reconnect. State is sent before online availability.
A frame containing only a static target yields occupied=true, moving=false.
Vacant is two false values. The controller does not fabricate vacancy.
Radar freshness is checked independently of Wi-Fi or MQTT connectivity.
After five seconds without a complete valid occupancy report it publishes
offline (within the 50 ms examination interval under normal scheduling).
If no well-formed report arrives for 60 seconds, the ESP restarts the radar
module over UART and retries after 2, 4, 8 and then every 16 minutes until
reports return. Each attempt is logged as a warning on the log topic. The ESP
itself stays online, sensitivity settings are kept, and no occupancy is
invented meanwhile. This recovers a radar left in configuration mode; it cannot
fix wiring, a wrong baud rate or a radar that ignores commands. Tuning with
HLKRadarTool may be interrupted if it stops reports for over a minute.
On abrupt power/network loss Mosquitto publishes the retained MQTT last will
after detecting connection loss; this is not instantaneous. MQTT keepalive
is 15 seconds. The ESP reconnects automatically; an extended Wi-Fi outage
can trigger a restart, but broker downtime alone does not.

ESPHome owns the UART with its native LD2410 component. The tiny C++ observer
in packages/radar_link.h checks the actual received report stream with the
same framing/target rules as the Python Habitatio decoder. This is necessary
because a change-filtered binary sensor, or even a deduplicated numeric
reading, cannot prove that a motionless radar is still reporting. The passive
observer never consumes bytes from the UART. ESP-IDF MQTT may retransmit
unacknowledged QoS 1 publishes; clients must treat messages idempotently.
No application-level backlog of readings is replayed.

### Acceptance checks before using lighting automations

1. Walk, stand still, leave, and wait for the radar's normal vacancy delay:
   check both flags and the 15 s heartbeat while unchanged.
2. With the node healthy, disconnect the radar TX line (do this with power
   removed if not using a safe removable signal connector). Test with a
   switch or removable UART connection while running if available. Confirm
   offline within about 5 s of stopping the frames, and health radar_valid=false.
   Reconnect and verify a valid live reading arrives before online. Leave it
   disconnected for over a minute once and check for the restart warning on
   the log topic. Power-cycle the node about ten times: it must come online
   every time.
3. Switch off the whole ESP; look for last will offline and eventual missing
   node heartbeat. Restore power and verify clean recovery.
4. Temporarily interrupt Wi-Fi or broker access for the **test node**; check
   recovery and absence of dangerous stale vacancy on reconnection. Do not
   stop the production broker merely to test one node.
5. Perform an authenticated OTA update and check that availability and
   readings recover after the restart.

## Remote management

From the central Pi, use the same YAML/configuration directory:

```sh
cd /opt/habitatio-esphome/repo/esp32
export PATH=/opt/habitatio-esphome/venv/bin:$PATH
esphome logs kitchen.yaml --device habitatio-kitchen-esp.local
esphome run kitchen.yaml --device habitatio-kitchen-esp.local
```

The first command streams encrypted API logs; the second compiles, updates
and streams logs. Use the actual LAN IP in place of .local if mDNS does
not resolve. OTA and API use their default ports 3232 and 6053. OTA has
ESPHome safe-mode recovery (USB is the final fallback). No SSH daemon,
package manager, SD card, or Home Assistant is needed at the edge.
If desired, install ESPHome Device Builder on the central Pi separately
(Docker on ARM64); ESPHome's old standalone CLI dashboard command is no
longer present in this version. The CLI works without Device Builder.

High-level configuration is centralised in packages/radar.yaml. Add rooms
by copying kitchen.yaml.example to <room>.yaml, setting a unique node_name
and sensor_id, and adding a new per-node encryption key in secrets.yaml.
The existing Linux and ESP32 nodes can run concurrently with different IDs.

## Central supervision (optional but recommended)

The ESPHome API checks the controller connectivity; the existing MQTT
availability concerns the radar, not merely the ESP. The included Python
supervisor distinguishes a live node with invalid radar frames from a silent
node and a missing/stale state report. It uses Paho MQTT, installed by
ESPHome in the virtual environment, and standard Python; it never publishes
or changes HomeKit. It does not interpret stale readings as vacancy.

```sh
cd /opt/habitatio-esphome/repo/esp32
umask 077
cp supervisor.toml.example supervisor.toml
# Edit mqtt.username/password and ids to match commissioned ESP nodes.
chmod 600 supervisor.toml
# Change User=pi in the service file if your central Pi login differs.
sudo install -m 0644 habitatio-esp-supervisor.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now habitatio-esp-supervisor
journalctl -u habitatio-esp-supervisor -f
```

It logs only health transitions, not household occupancy; a missing live
heartbeat is detected within 45 s. Healthy, UART/radar invalid, stale state,
node silent and broker unavailable are separate conditions. Add each ESP
sensor_id to ids and restart the service after editing its TOML.

The supervisor is advisory. It does not alter Homebridge; automatic lighting
off rules should still require fresh vacancy and fall back safely during
outages. MQTTThing uses availability as configured in the main README, but
HomeKit does not gain a separate 45 s expiry from this watchdog.

## Replace an existing node

Stop/disable the Pi service for the same production room (for example
`sudo systemctl disable --now habitatio@kitchen` on roo.local). Change only
sensor_id in kitchen.yaml to kitchen (keep node_name unique/stable) and
update by OTA. Update the supervisor ids accordingly. Never run two
publishers on the same presence/<id>/ topics, even though their MQTT client
IDs differ. The existing Homebridge topic subscriptions remain valid.
To roll back, power off the ESP before restarting the old Pi service.

## Validation

```sh
g++ -std=c++17 -Wall -Wextra -Werror -pedantic tests/radar_link.cpp -o /tmp/radar_link_test
/tmp/radar_link_test
python3 -m unittest discover -s tests -v
esphome config kitchen.yaml
esphome compile kitchen.yaml
```

The unit tests exercise frame validation, fragmented/combined UART reads,
unchanged reports, state changes, timeout, silent-radar restart timing, malformed/calibration frames,
reconnection and send failure; supervisor tests cover retained messages,
freshness, invalid radar and missing node signals. Actual hardware, RF range,
and the HomeKit end-to-end commissioning checks must still be verified.

Reference build: ESPHome 2026.12.1 / ESP-IDF 6.1.1, ESP32-S3 8 MB flash,
octal PSRAM; configuration validation and cross-compilation passed.
Compiled application occupies approximately 0.90 MB of a 3.93 MB app
partition; static RAM utilisation reported by the build was 110958 of
341760 bytes (32.5%). These figures do not include dynamic runtime memory
or establish behaviour on physical hardware.
