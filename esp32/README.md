# ESP32 radar sensor: step-by-step guide

This guide builds one room sensor from an ESP32 board and an LD2410C radar.
The sensor reports over Wi-Fi to the MQTT broker (Mosquitto) on your central
Raspberry Pi, and Homebridge can show it in Apple Home.

You flash and test the bare ESP32 first, and solder the radar on afterwards:

1. [Check that you have everything](#1-check-that-you-have-everything)
2. [Install the tools on the Pi](#2-install-the-tools-on-the-pi)
3. [Enter your settings and build the firmware](#3-enter-your-settings-and-build-the-firmware)
4. [Flash the bare ESP32](#4-flash-the-bare-esp32)
5. [Test the bare ESP32](#5-test-the-bare-esp32)
6. [Solder the radar](#6-solder-the-radar)
7. [Test the radar](#7-test-the-radar)
8. [Add the sensor to Apple Home](#8-add-the-sensor-to-apple-home)

Run every command on the central Pi, for example over SSH. The sensor is called
`radar1` throughout. That is only an example name, and you can
[use another](#use-another-name-or-add-another-sensor).

> **Already started with `kitchen.yaml`?** An earlier version of this guide used
> the name `kitchen`. Your files still work. Keep them, and read `kitchen.yaml`
> for `radar1.yaml`, `kitchen-esp` for `radar1` in MQTT topics, and
> `habitatio-kitchen-esp` for `habitatio-radar1`.

## 1. Check that you have everything

- **Waveshare ESP32-S3-Zero.** Both versions work: the plain one (4 MB flash, 2 MB
  PSRAM) and N8R8 (8 MB flash, 8 MB PSRAM). Know which one you have, because
  step 3 asks for it.
- **HLK-LD2410C radar**, four short wires and a soldering iron.
- **USB-C cable that carries data.** Many charging cables do not.
- **USB charger**, 5 V and at least 1 A, to power the finished sensor.
- **Central Raspberry Pi** with 64-bit Raspberry Pi OS and a working Mosquitto
  broker. If you have no broker yet, do
  [section 1 of the main README](../README.md#1-set-up-mqtt-on-the-pi-4b) first.
- **Your MQTT username and password**, and the name and password of a
  **2.4 GHz** Wi-Fi network. The ESP32 cannot use 5 GHz.

Do not solder anything yet. If the radar is already soldered on, leave it on,
check the joints for short circuits, and follow the same steps.

## 2. Install the tools on the Pi

ESPHome is the program that builds the firmware and installs it on the ESP32.
These commands install it and download this repository to
`/opt/habitatio-esphome`:

```sh
sudo apt install git python3-venv mosquitto-clients
sudo install -d -o "$USER" -g "$(id -gn)" -m 0750 /opt/habitatio-esphome
cd /opt/habitatio-esphome
git clone https://github.com/hasselmus/habitatio.git repo
python3 -m venv venv
venv/bin/pip install 'esphome==2026.12.1'
```

## 3. Enter your settings and build the firmware

**Run these two lines now, and again whenever you open a new SSH session.** They
take you to the right folder and make the `esphome` command available:

```sh
cd /opt/habitatio-esphome/repo/esp32
export PATH=/opt/habitatio-esphome/venv/bin:$PATH
```

Make your own copies of the two settings files:

```sh
cp radar1.yaml.example radar1.yaml
cp secrets.yaml.example secrets.yaml
chmod 600 secrets.yaml
```

Print the Pi's IP address and a new random key. You need both in a moment:

```sh
hostname -I
openssl rand -base64 32
```

Open the secrets file with `nano secrets.yaml` and replace the values between the
quotation marks:

| Setting | What to enter |
| --- | --- |
| `wifi_ssid` | Name of your 2.4 GHz Wi-Fi network |
| `wifi_password` | Wi-Fi password |
| `mqtt_host` | The Pi's IP address: the first one `hostname -I` printed |
| `mqtt_user` | Your MQTT username |
| `mqtt_password` | Your MQTT password |
| `radar1_api_key` | The whole line `openssl` printed, including the final `=` |

Save with Ctrl+O and Enter, then leave with Ctrl+X. In your router, reserve the
Pi's IP address so that it does not change later.

Now set your board version. `radar1.yaml` is ready for the plain ESP32-S3-Zero, so
change nothing if you have that one. For the N8R8 version, open it with
`nano radar1.yaml` and change these two lines:

| Board | `flash_size` | `psram_mode` |
| --- | --- | --- |
| ESP32-S3-Zero (4 MB flash, 2 MB PSRAM) | `4MB` | `quad` |
| ESP32-S3-Zero N8R8 (8 MB flash, 8 MB PSRAM) | `8MB` | `octal` |

Not sure which one you have? [Ask the board](#find-out-which-board-you-have).

Build the firmware:

```sh
esphome compile radar1.yaml
```

The first build downloads a lot and can take a long time on a Pi. Later builds
are faster.

**Continue when you see** `Successfully compiled program.`

## 4. Flash the bare ESP32

1. Hold down the **BOOT** button on the ESP32.
2. While holding it, connect the board to a USB port on the Pi.
3. Wait two seconds, then release BOOT. The board is now waiting for firmware.
4. Find its port:

   ```sh
   ls /dev/ttyACM*
   ```

   This normally prints `/dev/ttyACM0`. If it prints an error or nothing, go to
   [The Pi does not find the board](#the-pi-does-not-find-the-board).
5. Install the firmware. If your port has another number, change it here:

   ```sh
   esphome run radar1.yaml --device /dev/ttyACM0 --no-logs
   ```

   **Continue when you see** `Successfully uploaded program.`
6. **Unplug the board, then plug it in again without touching BOOT.** This starts
   the new firmware. Always do this, because the board may otherwise keep
   waiting for firmware.

## 5. Test the bare ESP32

Leave the board plugged into the Pi and listen for its messages:

```sh
read -rsp 'MQTT password: ' mqtt_password; echo
mosquitto_sub -h localhost -u habitatio -P "$mqtt_password" -v \
  -t 'presence/radar1/#' -t 'habitatio/radar1/#'
```

If your MQTT username is not `habitatio`, change it after `-u`. Within about
30 seconds you should see lines like these:

```text
presence/radar1/availability offline
habitatio/radar1/health {"radar_valid":false}
habitatio/radar1/rssi -58
```

**The test has passed when the `health` line appears and repeats every
15 seconds.** The firmware, Wi-Fi and MQTT all work. `false` and `offline` are
correct here, because no radar is connected. Ignore any warning about a missing
radar for the same reason. A few other lines with settings are also normal, and
the board's LED shines [magenta](#what-the-led-means).

No `health` line after a minute? Go to
[The bare board sends nothing](#the-bare-board-sends-nothing). Do not solder until
this test passes.

Press Ctrl+C to stop listening.

## 6. Solder the radar

**Unplug the ESP32 first.** Then connect four wires, going by the labels printed
on the boards:

| ESP32 | Radar |
| --- | --- |
| 5V | VCC |
| GND | GND |
| GP4 | RX |
| GP5 | TX |

- Leave the radar's OUT pin unconnected.
- Never connect 5V to the ESP32's 3V3 pad or to a GP pad. That can destroy it.
- Check for solder bridges between neighbouring pads before you apply power.

You will not need to unsolder the radar later. Updates go over Wi-Fi, and GP4 and
GP5 are not used for flashing.

## 7. Test the radar

1. Plug the ESP32 into the USB charger, or back into the Pi. Do not touch BOOT.
2. Run the listening command from [step 5](#5-test-the-bare-esp32) again.
3. Within about 15 seconds you should see:

   ```text
   presence/radar1/state {"occupied":true,"moving":true}
   presence/radar1/availability online
   habitatio/radar1/health {"radar_valid":true}
   ```

   **`"radar_valid":true` means the radar works.** If it stays `false`, go to
   [The radar stays invalid](#the-radar-stays-invalid). You also get a
   `habitatio/radar1/radar` line every second and a list of the radar's settings.
   Both are explained in [Tune the radar](#tune-the-radar).
4. Try it out:
   - Walk around: `occupied` and `moving` are both `true`.
   - Stand or sit still: `occupied` stays `true`, and `moving` becomes `false` after
     about 2 seconds.
   - Leave the radar's view: after a delay, both become `false`.

Then mount the sensor indoors in a non-metallic box, with the radar's antenna side
facing the room. Keep metal and wires away from the front of the radar and from
the ESP32's antenna.

## 8. Add the sensor to Apple Home

Follow [section 5 of the main README](../README.md#5-expose-sensors-to-homekit).
In the example there, replace `presence/kitchen/` with `presence/radar1/` in both
topics, and choose your own `name`.

The sensor is now finished. The rest of this page is for when you need it.

## Add a light sensor

A VEML7700 light sensor can share the ESP32 with the radar, or have an ESP32 of
its own. It publishes the same topics and values as the Raspberry Pi version in
the main README: lux to `light/<name>/lux`, and `online` or `offline` to
`light/<name>/availability`.

### Wire the light sensor

**Unplug the ESP32 first.** Go by the labels printed on the boards:

| ESP32 | VEML7700 board |
| --- | --- |
| 3V3 | VIN (or VCC) |
| GND | GND |
| GP1 | SDA |
| GP2 | SCL |

- These pins are free with or without the radar, on both ESP32 versions.
- Use 3V3, **not 5V**. On some sensor boards, 5 V power also puts 5 V on SDA and
  SCL, which can damage the ESP32.
- With a radar, its GND wire and the light sensor's GND wire share the ESP32's GND
  pad. The radar's other three wires stay as they are.
- Leave any other pins, such as `3Vo` or `INT`, unconnected.
- Keep the wires short, preferably under 30 cm.

Let the sensor see the room's light through a hole or clear window in the box,
and shield it from the ESP32's own LED. Next to a radar the LED is lit by default.
[Switch it off](#what-the-led-means) if it affects the readings.

### Radar and light sensor on one ESP32

1. In the sensor's settings file, such as `radar1.yaml`, have both lines under
   `packages`. In a new file, just remove the `#` before `lux`:

   ```yaml
   packages:
     radar: !include packages/radar.yaml
     lux: !include packages/lux.yaml
   ```

2. Install it: over USB for a new sensor
   ([step 4](#4-flash-the-bare-esp32)), or
   [over Wi-Fi](#update-the-firmware-over-wi-fi) for one already in use.
3. Unplug the ESP32, connect the light sensor and plug it in again.

The light topics use the sensor's name, for example `light/radar1/lux`.

### Light sensor only

Follow steps 2 to 5 of the guide with `lux1` wherever it says `radar1`, and
start from the other template: `cp lux1.yaml.example lux1.yaml`. Add its key to
`secrets.yaml` as `lux1_api_key`.

The test in step 5 differs, because there is no `health` line and the LED stays
off. Listen with `-t 'light/lux1/#' -t 'habitatio/lux1/#'` instead. The bare board
passes when `light/lux1/availability offline` appears and `habitatio/lux1/rssi`
repeats every 30 seconds. Then wire the light sensor.

### Test the light sensor

Run this on the central Pi, with your own name for `radar1`:

```sh
read -rsp 'MQTT password: ' mqtt_password; echo
mosquitto_sub -h localhost -u habitatio -P "$mqtt_password" -v -t 'light/radar1/#'
```

You should see a number and `online`. Cover the sensor and the number should drop
within about 15 seconds. In good light a reading comes every 5 seconds, in darkness
about every 10, because the sensor then measures for longer.

If it stays `offline`, unplug the ESP32 and check that SDA and SCL are not swapped.
The ESP32 looks for the sensor only when it starts, so always replug it after
changing the wiring.

### Show it in Apple Home

Use [homebridge-tigger.json](../examples/homebridge-tigger.json) as in the main
README, and replace `light/tigger/` with `light/radar1/` in both topics.

**Moving a light sensor from a Raspberry Pi?** You can keep its topics, so that
Homebridge needs no change. For one called `tigger`:

1. On that Raspberry Pi, run `sudo systemctl disable --now habitatio@tigger`. Two
   devices must not publish the same topics.
2. Add `lux_id: tigger` below `sensor_id` in the ESP32's settings file, with the
   same indentation, and install it.

**With both sensors on one ESP32**, a sudden power or Wi-Fi loss marks only the
presence sensor as offline. The light sensor then keeps its last value and `online`
until the ESP32 is back, because MQTT lets a device leave only one such message. A
light-only ESP32 does not have this limitation, and a faulty light sensor is
reported as `offline` in both cases.

## What the LED means

| Colour | Meaning |
| --- | --- |
| Red | Movement |
| Green | Someone is present but still |
| Blue | Nobody detected |
| White | Empty-room calibration is running |
| Magenta | No valid reports from the radar |
| Yellow | Radar works, but there is no connection to the MQTT broker |
| Off | Switched off, or no power |

The setting below switches the LED off, and it stays off after a power cut. Send
`ON` to bring it back.

```sh
radar_set switch/status_led OFF
```

`radar_set` is defined in the next section.

## Tune the radar

The radar sees roughly 5 to 6 m in a 120° cone. It can also pick up movement
**behind it** and through thin walls, for example a neighbour's. Everything here
works over MQTT, so you do not need to be near the sensor.

Define this helper once per SSH session, on the Pi:

```sh
read -rsp 'MQTT password: ' mqtt_password; echo
radar_set() {
  mosquitto_pub -h localhost -u habitatio -P "$mqtt_password" \
    -t "habitatio/radar1/$1/command" -m "$2"
}
```

### See what the radar detects

```sh
mosquitto_sub -h localhost -u habitatio -P "$mqtt_password" -v -t 'habitatio/radar1/radar'
```

One line arrives per second:

```text
{"moving":true,"moving_cm":310,"moving_signal":62,"still":true,"still_cm":480,"still_signal":41,"detection_cm":310}
```

| Field | Meaning |
| --- | --- |
| `moving`, `still` | Whether the radar sees a moving and a still target. Both can be true |
| `moving_cm`, `still_cm` | Distance to each target. Ignore it when the matching flag is `false` |
| `moving_signal`, `still_signal` | Strength of each target, 0 to 100 |
| `detection_cm` | The radar's own overall detection distance |

The radar measures distance but not direction, so a person 3 m behind it looks the
same as one 3 m in front.

For more detail, run `radar_set switch/gate_details ON`. The radar divides its
range into nine steps of 0.75 m called gates, and each line then also contains:

- `moving_gates` and `still_gates`: the signal in gates 0 to 8. Gate 4, for
  example, covers about 3 to 3.75 m.
- `light`: the radar's own light sensor, 0 to 255.

A gate detects someone when its signal is higher than its threshold. Gate details
switch off again when the radar restarts.

### Calibrate the empty room

The radar can measure the background signal and set all thresholds itself. This
needs radar firmware 2.44 or later, which the topic
`habitatio/radar1/sensor/radar_firmware/state` shows.

1. Mount the sensor, with any shielding, where it will stay.
2. Leave the room and close the door. Anyone moving within range **on the other
   side of a wall** counts too. Calibrating while they move makes the radar less
   sensitive at that distance, also inside your room.
3. Run this from outside the room:

   ```sh
   radar_set button/calibrate_empty_room PRESS
   ```

4. Stay out for a minute, then check the result:

   ```sh
   mosquitto_sub -h localhost -u habitatio -P "$mqtt_password" -C 1 \
     -t 'habitatio/radar1/sensor/calibration_result/state'
   ```

`Success` means the new thresholds are stored in the radar. `Refused` means that the
radar's firmware is too old. After `Failed`, `Unconfirmed` or `Timed out`, try again.
The sensor normally reports `offline` while it calibrates.

Afterwards, check that the sensor still notices you at the far end of the room.

### Change settings by hand

The radar stores these itself, so they survive a power cut and firmware updates.

| Command | What it does |
| --- | --- |
| `radar_set number/max_move_gate 8` | Range for movement, as a number of 0.75 m steps, 2 to 8. 8 is the full 6 m |
| `radar_set number/max_still_gate 8` | The same for still people |
| `radar_set number/vacancy_delay 5` | Seconds without detection before the room counts as vacant |
| `radar_set number/gate_4_move_threshold 30` | Movement threshold for gate 4. Higher is less sensitive, 100 ignores the gate |
| `radar_set number/gate_4_still_threshold 40` | The same for still people |
| `radar_set button/radar_factory_reset PRESS` | Undoes calibration and all changes in this table |

The current values are on the same topics with `state` instead of `command`. The
radar restarts after a change to the first three.

The two range settings **count** steps, while gates are numbered from 0. A range of
6 therefore means 4.5 m and uses gates 0 to 5:

| Range setting | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Reaches | 1.5 m | 2.25 m | 3 m | 3.75 m | 4.5 m | 5.25 m | 6 m |
| Last gate used | 1 | 2 | 3 | 4 | 5 | 6 | 7 |

## If something goes wrong

### Find out which board you have

Put the board in BOOT mode as in [step 4](#4-flash-the-bare-esp32), then run:

```sh
esptool --port /dev/ttyACM0 flash-id
```

Look for the detected flash size, `4MB` or `8MB`. A board flashed with the wrong
setting may restart endlessly. Correct the two lines in its settings file and
repeat step 4 over USB.

### The Pi does not find the board

`ls /dev/ttyACM*` finds nothing when the Pi has not detected the ESP32 over USB.
Try these in order, and repeat the BOOT procedure from step 4 each time:

1. Check that the board is plugged into the Pi and that you run the command on
   the Pi, not on your own computer.
2. Try another USB cable, one you know carries data. This is the most common cause.
3. Try another USB port, directly on the Pi and not through a hub.
4. Run `lsusb` and look for `Espressif`:
   - **Listed, but still no port:** run `sudo modprobe cdc_acm` and check again.
   - **Not listed:** run `sudo dmesg | tail -n 20` just after plugging in the
     board. No new lines points to the cable or the board. Lines with `error -71`
     or `unable to enumerate` point to a bad cable or connection, or weak power.

### Permission denied when flashing

Run `sudo usermod -aG dialout "$USER"`, log out of the Pi, log in again and repeat
step 4.

### The bare board sends nothing

1. If `mosquitto_sub` itself prints an error, the username or password you typed
   is wrong, or Mosquitto is not running.
2. Unplug the board and plug it in again **without** touching BOOT. Wait a minute.
3. Look at the board's own log. Press Ctrl+C to leave it:

   ```sh
   esphome logs radar1.yaml --device /dev/ttyACM0
   ```

| The log shows | What to do |
| --- | --- |
| Repeated `wifi` lines, such as `No matching network found` or `Connecting to network failed` | Check `wifi_ssid` and `wifi_password`, and that the network is 2.4 GHz |
| Repeated `mqtt` lines, such as `Disconnected` | Check `mqtt_host`, `mqtt_user` and `mqtt_password` |
| `waiting for download` | The board is still waiting for firmware. Replug it without touching BOOT |
| Nothing at all | Normal for a board that works, since it only logs while connecting or when something is wrong. If the `health` line is still missing, repeat step 4 |

After changing `secrets.yaml`, repeat step 4 to install the new settings.

### The radar stays invalid

1. Unplug the power and check the wires. GP4 goes to the radar's **RX**, and GP5
   to its **TX**. Swapping these two is the most common mistake.
2. Check that VCC goes to 5V and not to 3V3, and look for weak joints.
3. If you have ever changed the radar's baud rate, set it back to 256000 with the
   HLKRadarTool phone app.

## Update the firmware over Wi-Fi

Run the two lines from the start of [step 3](#3-enter-your-settings-and-build-the-firmware),
then:

```sh
git pull
esphome run radar1.yaml --device habitatio-radar1.local --no-logs
```

If the Pi cannot find `habitatio-radar1.local`, use the sensor's IP address from
your router instead. To see the log over Wi-Fi, run
`esphome logs radar1.yaml --device habitatio-radar1.local`.

Sensors installed before the board setting existed are N8R8 and need no change:
settings files without `flash_size` and `psram_mode` still build for N8R8. Change
the board setting of an installed sensor only over USB, never over Wi-Fi.

## Use another name or add another sensor

Every sensor needs its own name, settings file and key. For a sensor called `hall`:

1. Copy the template: `cp radar1.yaml.example hall.yaml`
2. In `hall.yaml`, change `habitatio-radar1` to `habitatio-hall`, `radar1` to
   `hall`, and `radar1_api_key` to `hall_api_key`. Set `flash_size` and
   `psram_mode` for this board, as in step 3.
3. Run `openssl rand -base64 32` and add the result to `secrets.yaml` on a new
   line: `hall_api_key: "THE_NEW_KEY"`
4. Follow the guide from `esphome compile`, using `hall` wherever it says `radar1`.

If the main README's Raspberry Pi version of the sensor already uses a name, choose
a different one here. Two sensors must never share a name.

## Optional: log when a sensor stops working

The supervisor is a small service on the Pi that writes to the system log when a
sensor goes silent or its radar fails. It covers sensors with a radar, not light-only
ones. It does not send notifications or change
anything in Apple Home.

Run the two lines from the start of step 3, then create its settings file:

```sh
cp supervisor.toml.example supervisor.toml
chmod 600 supervisor.toml
nano supervisor.toml
```

Enter your MQTT username and password. In `ids`, list your sensors, for example
`["radar1", "hall"]`. If your login on the Pi is not `pi`, also change `User=pi` in
`habitatio-esp-supervisor.service`. Then start it:

```sh
sudo install -m 0644 habitatio-esp-supervisor.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now habitatio-esp-supervisor
journalctl -u habitatio-esp-supervisor -f
```

After editing `supervisor.toml`, run
`sudo systemctl restart habitatio-esp-supervisor`.

## Technical reference

You do not need this section to build or use a sensor.

| Topic | Payload |
| --- | --- |
| presence/radar1/state | JSON booleans occupied and moving; QoS 1, not retained |
| presence/radar1/availability | online or offline; QoS 1, retained |
| habitatio/radar1/health | JSON boolean radar_valid, every 15 seconds and on change; QoS 0 |
| habitatio/radar1/rssi | Wi-Fi signal strength in dBm, every 30 seconds |
| habitatio/radar1/uptime | Seconds since start, every 30 seconds |
| habitatio/radar1/log | Warnings and errors |
| habitatio/radar1/radar | JSON snapshot of the newest radar report, at most once per second while valid; QoS 0, not retained |
| light/radar1/lux | With a light sensor: lux as a plain number, on change and at least every 15 seconds; QoS 1, not retained |
| light/radar1/availability | With a light sensor: online or offline; QoS 1, retained. Offline after 30 seconds without a reading |
| habitatio/radar1/number, switch, button, sensor, binary_sensor | ESPHome entities for tuning; state retained, commands on .../command |

A state report is sent on a change and at least every 15 seconds while the
radar is valid, plus on reconnect. State is sent before online availability.
A frame containing only a static target yields occupied=true, moving=false,
except that moving stays true for 2 seconds after the last moving target. This
stops it from toggling when a signal hovers around the radar's threshold. The LED
follows the same rule. Vacancy is never delayed, and habitatio/radar1/radar shows
the radar's own unfiltered flags.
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

The radar UART runs at 256000 baud, 8N1. MQTT on port 1883 is unencrypted, so keep
it and the sensor's ports 3232 (updates) and 6053 (logs) on your local network.
Shared firmware settings are in packages/: base.yaml (board, Wi-Fi, MQTT),
radar.yaml (radar and LED, includes base.yaml) and lux.yaml (light sensor).

The VEML7700 is on I2C at address 0x10 and 100 kHz, with SDA on GPIO1 and SCL on
GPIO2. ESPHome's native component reads it and adapts gain and exposure to the
light. packages/lux_link.h converts the result with the same factor (0.0042 lx per
count at the highest sensitivity) and high-light correction as habitatio/light.py.

### Bench tests for firmware changes

These go further than step 7. Test 2 needs a removable radar connector, so skip it
on a soldered sensor.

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
4. Temporarily interrupt Wi-Fi or broker access for the node; check
   recovery and absence of dangerous stale vacancy on reconnection. Do not
   stop the production broker merely to test one node.
5. Perform an authenticated OTA update and check that availability and
   readings recover after the restart.

### Software checks

```sh
g++ -std=c++17 -Wall -Wextra -Werror -pedantic tests/radar_link.cpp -o /tmp/radar_link_test
/tmp/radar_link_test
g++ -std=c++17 -Wall -Wextra -Werror -pedantic tests/lux_link.cpp -o /tmp/lux_link_test
/tmp/lux_link_test
python3 -m unittest discover -s tests -v
esphome config radar1.yaml
esphome compile radar1.yaml
```

The unit tests exercise frame validation, fragmented/combined UART reads,
unchanged reports, state changes, timeout, silent-radar restart timing, malformed/calibration frames,
reconnection, send failure, radar details and LED states; supervisor tests cover retained messages,
freshness, invalid radar and missing node signals. The light tests cover conversion,
heartbeat, timeout and reconnection. Actual hardware, RF range,
and the HomeKit end-to-end commissioning checks must still be verified.

Reference builds with ESPHome 2026.12.1 / ESP-IDF 6.1.1, all successful:

| Sensors | Board | App size | App partition | Static RAM |
| --- | --- | --- | --- | --- |
| Radar | 4 MB, quad | 0.95 MB | 1.84 MB | 33.9% |
| Light | 4 MB, quad | 0.89 MB | 1.84 MB | 31.8% |
| Radar and light | 4 MB, quad | 0.97 MB | 1.84 MB | 34.2% |
| Radar and light | N8R8 | 0.97 MB | 3.93 MB | 34.8% |

These figures do not include dynamic runtime memory or establish behaviour on
physical hardware. The 4 MB board and the light sensor are not yet tested there.
