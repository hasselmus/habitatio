# Habitatio

Habitatio reads a Hi-Link LD2410C radar over UART or Bluetooth LE on a Raspberry Pi. This guide sets up one kitchen radar, a new MQTT broker, and an occupancy sensor in Apple Home.

**How the reports get to Apple Home.** The sensor Pi runs Habitatio, which **publishes** reports to Mosquitto on the Pi 4B. Mosquitto is the **broker**. It delivers each report to clients that **subscribe** to its **topic**, a name such as `presence/kitchen/state`. On the 4B, the Homebridge MQTTThing plugin subscribes and turns those reports into an Apple Home sensor.

Run one Habitatio service instance per radar and give each radar a unique ID, such as `kitchen`. The sensor Pi can be a Zero 2 W or the central Pi 4B.

## 1. Set up MQTT on the Pi 4B

Run this section on the **Pi 4B** that runs Homebridge, called `pi.local` in the examples. Set up Mosquitto once for all your sensors. If you already have an MQTT broker, skip the broker installation below and use your existing broker address, port and credentials in sections 3–5.

### Install the broker and create a login

```sh
sudo apt install mosquitto mosquitto-clients
sudo mosquitto_passwd -c /etc/mosquitto/habitatio.passwd habitatio
sudo chown root:mosquitto /etc/mosquitto/habitatio.passwd
sudo chmod 640 /etc/mosquitto/habitatio.passwd
```

`mosquitto` is the broker. `mosquitto-clients` provides the test commands. When `mosquitto_passwd` prompts, choose a password for the MQTT username `habitatio`. You will enter the same MQTT login on the sensor Pi, in the test commands and in Homebridge. It is separate from your SSH and Homebridge logins. Use `-c` only when creating the password file for the first time, because it replaces the file.

### Let the sensor Pi reach the broker

Open the configuration file with `sudoedit /etc/mosquitto/conf.d/habitatio.conf`. Paste the following three lines into the editor and save the file.

```conf
listener 1883
allow_anonymous false
password_file /etc/mosquitto/habitatio.passwd
```

The listener lets the sensor Pi connect over the LAN on port 1883. The other lines tell Mosquitto to require the login you just created. Use this plain MQTT listener on your local network. For encrypted MQTT, use a TLS listener and configure the clients for it.

```sh
sudo systemctl enable mosquitto
sudo systemctl restart mosquitto
systemctl is-active mosquitto
```

The last command should print `active`. If it does not, check `sudo journalctl -u mosquitto -n 30 --no-pager` for the configuration or startup error.

### Test the broker before connecting the radar

Open **two SSH sessions to the Pi 4B**. In the first, run the commands below. Enter the MQTT password when prompted, then leave the subscriber running.

```sh
read -rsp 'MQTT password: ' mqtt_password
printf '\n'
mosquitto_sub -h localhost -p 1883 -u habitatio -P "$mqtt_password" -t 'habitatio/test' -v
unset mqtt_password
```

In the second session, publish a test message.

```sh
read -rsp 'MQTT password: ' mqtt_password
printf '\n'
mosquitto_pub -h localhost -p 1883 -u habitatio -P "$mqtt_password" -t 'habitatio/test' -m 'working'
unset mqtt_password
```

The first session should print `habitatio/test working`. That confirms the broker accepts your login and delivers messages. Press **Ctrl+C** in the first session to stop the subscriber.

## 2. Connect one radar

For UART, switch off the Pi before wiring. These are **physical header pin numbers** on the Pi.

| LD2410C | Pi Zero 2 W |
| --- | --- |
| VCC | Pin 2 (5 V) |
| GND | Pin 6 (ground) |
| TX | Pin 10 (GPIO15 / RX) |
| RX | Pin 8 (GPIO14 / TX) |

Habitatio reads both flags from UART, so the radar's `OUT` pin can be left disconnected. If you have already wired it to GPIO17, it can remain connected with GPIO17 configured as an input. Run `sudo raspi-config`, select **Interface Options → Serial Port**, disable the serial login shell, enable the serial hardware, and reboot. The default device is `/dev/serial0` at 256,000 baud, 8N1. If reports are corrupted on the Zero's default mini UART, consult Raspberry Pi's [UART configuration](https://www.raspberrypi.com/documentation/computers/configuration.html#configure-uarts) for moving PL011 to the header.

For BLE, provide 5 V and ground to the radar locally, ensure BlueZ is running on the Pi, and find the radar's MAC address with `bluetoothctl --timeout 12 scan on`. Close HLKRadarTool before starting the service since each radar accepts one BLE client.

## 3. Install on the sensor Pi

Use Raspberry Pi OS Bookworm or later with Python 3.11+. Install the prerequisites and clone Habitatio on the sensor Pi.

```sh
sudo apt install git python3-venv
git clone https://github.com/hasselmus/habitatio.git "$HOME/habitatio"
```

If you already cloned Habitatio, use your existing checkout. Enter the repository directory containing `pyproject.toml` and stay there for the remaining commands. For BLE, install BlueZ if needed and substitute `'.[ble]'` for `.` on the pip line.

```sh
cd "$HOME/habitatio"
sudo useradd --system --user-group --no-create-home --shell /usr/sbin/nologin habitatio
sudo python3 -m venv /opt/habitatio
sudo /opt/habitatio/bin/pip install .
sudo install -d -m 0750 -o root -g habitatio /etc/habitatio
sudo install -m 0640 -o root -g habitatio examples/kitchen.toml /etc/habitatio/kitchen.toml
sudoedit /etc/habitatio/kitchen.toml
```

In `/etc/habitatio/kitchen.toml`, find the existing `[mqtt]` section and set these values. Replace `replace-me` with the password you set on the 4B. For `host`, use the 4B's hostname or LAN IP address. If `pi.local` does not resolve on the sensor Pi, use the LAN IP address.

```toml
[mqtt]
host = "pi.local"
port = 1883
username = "habitatio"
password = "replace-me"
```

For a TLS broker, set its port and `ca_file` to a PEM CA certificate accessible to the service. For BLE, replace the `[radar]` section with the following and use the actual MAC address and password.

```toml
[radar]
transport = "ble"
address = "12:34:56:78:9A:BC"
password = "HiLink"
```

Validate and start the service:

```sh
sudo -u habitatio /opt/habitatio/bin/habitatio --config /etc/habitatio/kitchen.toml --check-config
sudo install -m 0644 examples/habitatio@.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now habitatio@kitchen
journalctl -u habitatio@kitchen -f
```

For another radar, use a distinct ID and config filename and enable the corresponding service instance. Stop the instance before opening the same UART or tuning the same BLE radar from your phone.

## 4. Check reports before connecting lighting rules

On the **Pi 4B**, subscribe to the kitchen topics. This is the same command used to test the broker, with `presence/kitchen/+` as the topic filter. The `+` matches either `state` or `availability`. If you chose a different radar ID, replace `kitchen` in the filter.

```sh
read -rsp 'MQTT password: ' mqtt_password
printf '\n'
mosquitto_sub -h localhost -p 1883 -u habitatio -P "$mqtt_password" -t 'presence/kitchen/+' -v
unset mqtt_password
```

| Topic | What you should see |
| --- | --- |
| `presence/kitchen/state` | `{"occupied": true, "moving": false}` when someone is sitting still. Both fields are `false` when the radar sees an empty room. |
| `presence/kitchen/availability` | `online` after a valid reading, or `offline` when the radar or its reporting service is unavailable. |

Walk into the room, stand still, then leave and wait for vacancy. The first state report can take up to 15 seconds to arrive after subscribing. When you stop the Habitatio service on the sensor Pi with `sudo systemctl stop habitatio@kitchen`, the subscriber should show `offline`. Start it again with `sudo systemctl start habitatio@kitchen`.

If the broker test worked but you get no radar reports, check `journalctl -u habitatio@kitchen -n 30 --no-pager` on the **sensor Pi**. If Habitatio cannot connect to MQTT, check the 4B address, port and MQTT login in `kitchen.toml`. If Habitatio connects to MQTT but reports no valid radar data, check the wiring and serial settings or the BLE connection.

Habitatio sends state on change and every 15 seconds at QoS 1. State is unretained, so a new subscriber waits for a live reading. Availability is retained, meaning the broker keeps the last `online` or `offline` message for new subscribers. The radar timeout defaults to 5 seconds. After reconnect, Habitatio sends the current reading. For a consumer with a state-expiry setting, use 45 seconds with the default heartbeat.

## 5. Expose sensors to HomeKit

### Install the matching Homebridge plugin

In the **Homebridge web UI** on the Pi 4B, open **Plugins** and search for `homebridge-mqttthing`. Select the package named **`homebridge-mqttthing`** by **`@arachnetech`** and click **Install**. Use the exact package name and author to identify the result. [MQTTThing project](https://github.com/arachnetech/homebridge-mqttthing)

### Add the kitchen occupancy sensor

1. Open **Config** in the Homebridge UI to edit `config.json`.
2. Find the top-level `"accessories": [ ... ]` list. Paste the object below *inside* the square brackets. If there are existing accessories, add a comma between the last existing object and the new one. If the list is empty, paste the object between `[` and `]`.
3. Replace `replace-me` with your MQTT password. `mqtt://localhost:1883` means MQTTThing connects to Mosquitto on the same Pi 4B. If your broker runs elsewhere, use its hostname and port instead. Keep `presence/kitchen/…` aligned with the radar ID in `kitchen.toml`.
4. Save the configuration and restart Homebridge from the UI.

```json
{
  "accessory": "mqttthing",
  "type": "occupancySensor",
  "name": "Kitchen occupancy",
  "url": "mqtt://localhost:1883",
  "username": "habitatio",
  "password": "replace-me",
  "onlineValue": "online",
  "offlineValue": "offline",
  "topics": {
    "getOccupancyDetected": "presence/kitchen/state$.occupied",
    "getOnline": "presence/kitchen/availability"
  }
}
```

MQTTThing subscribes to `presence/kitchen/state` and uses the `$.occupied` suffix to read the `occupied` field from each JSON report. The whole value goes into the topic field as one string. The separate availability topic lets MQTTThing mark the accessory as unavailable. [MQTTThing configuration reference](https://github.com/arachnetech/homebridge-mqttthing/blob/master/docs/Configuration.md)

With the sensor Pi running, open Apple Home and look for **Kitchen occupancy**. If your Homebridge is already paired, the new sensor should appear under that bridge. Walk into the room and check the occupancy indicator, then leave and check that it clears. If the MQTT subscriber sees updates but the accessory does not, check the Homebridge logs and compare its `url`, credentials and topic names with the working setup.

The pasteable example is also in [homebridge-kitchen.json](examples/homebridge-kitchen.json). To expose a second accessory for radar motion, duplicate the object with a different name, set `type` to `motionSensor`, rename `getOccupancyDetected` to `getMotionDetected`, and change `$.occupied` to `$.moving` at the end of the topic string.

### Connect lighting rules after commissioning

MQTTThing can report an accessory as unavailable, but the Apple Home display may take time to update. [home-assistant-kitchen.yaml](examples/home-assistant-kitchen.yaml) is an alternative consumer for rules that need a freshness timeout. Merge its `binary_sensor` entries under your existing `mqtt:` configuration.

For the kitchen, keep PIR as the switch-on trigger. Commission radar vacancy separately before replacing the fixed PIR off-timer. For radar-based switch-off, require continuous, fresh vacancy for 60 seconds and cancel the timer if occupancy returns, the PIR fires, or availability is lost. During an outage, use the PIR timer as the fallback.

## Add a VEML7700 light sensor

This section connects the sensor to a Raspberry Pi. It can also be [connected to an ESP32](esp32/README.md#add-a-light-sensor), with or without a radar.

The light sensor can use the same Mosquitto broker and MQTTThing plugin as the radar. The example runs on `tigger.local`, with Mosquitto and Homebridge on `pi.local`. It works with a Pi Zero W running 32-bit Raspberry Pi OS Trixie Lite.

### On Tigger

Enable I²C and check that `sudo i2cdetect -y 1 0x10 0x10` shows `10`. Use the 3.3 V header supply (physical pin 1), SDA/GPIO2 (pin 3), SCL/GPIO3 (pin 5) and ground (for example pin 9).

Install from the repository. If you already have a checkout, run `git pull --ff-only` there and continue from the `cd` line using its path.

```sh
sudo apt install git python3-venv
git clone https://github.com/hasselmus/habitatio.git "$HOME/habitatio"
cd "$HOME/habitatio"
id -u habitatio >/dev/null 2>&1 || sudo useradd --system --user-group --no-create-home --shell /usr/sbin/nologin habitatio
sudo usermod -aG i2c habitatio
sudo python3 -m venv /opt/habitatio
sudo /opt/habitatio/bin/pip install '.[light]'
sudo install -d -m 0750 -o root -g habitatio /etc/habitatio
sudo install -m 0640 -o root -g habitatio examples/tigger.toml /etc/habitatio/tigger.toml
sudoedit /etc/habitatio/tigger.toml
```

Replace `replace-me` in the TOML file with your existing MQTT password. Use the same username as the radar. The default `pi.local` points to the Pi 4B. If necessary, use its LAN IP address.

```sh
sudo -u habitatio /opt/habitatio/bin/habitatio --config /etc/habitatio/tigger.toml --check-config
sudo install -m 0644 examples/habitatio@.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now habitatio@tigger
journalctl -u habitatio@tigger -n 25 --no-pager
```

The VEML7700 is read every five seconds by default. It publishes a plain number in lux to `light/tigger/lux`, plus `online` or `offline` to `light/tigger/availability`. A reading below HomeKit's minimum is reported as 0.0001 lux.

### On the Pi 4B

Test the reading in a shell on `pi.local`. Cover the sensor and uncover it. Expect the number to change within a few seconds.

```sh
read -rsp 'MQTT password: ' mqtt_password
printf '\n'
mosquitto_sub -h localhost -u habitatio -P "$mqtt_password" -t 'light/tigger/+' -v
unset mqtt_password
```

In **Homebridge → Config**, add the object from [homebridge-tigger.json](examples/homebridge-tigger.json) inside the top-level `accessories` array. Use a comma to separate it from the previous object if there is one. Replace `replace-me` with the same MQTT password, then save and restart Homebridge. The lux topic already holds a number, which MQTTThing passes directly to HomeKit without an `apply` line. Look for **Tigger light level** in Apple Home.

## ESP32-S3 UART nodes

For small dedicated radar and light sensor nodes without a full Linux installation, see the [ESPHome firmware and central Raspberry Pi supervision guide](esp32/README.md). These nodes use the existing MQTT topics and coexist with Raspberry Pi nodes.

## Log and view all sensors

The optional [hub](docs/hub.md) runs on the Pi 4B. It records every radar, shows live status and a timeline on a web page, can add a floor plan and Matter motion sensors, and suggests thresholds for noticing people who sit or lie still.

## Development

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[ble,light]'
.venv/bin/python -m unittest discover -s tests -v
```

The [Hi-Link protocol reference](https://github.com/ncmreynolds/ld2410/blob/main/docs/HLK-LD2410C_protocol.md) describes the report frames and BLE authentication.
