# Habitatio

Habitatio reads a Hi-Link LD2410C radar over UART or Bluetooth LE on a Raspberry Pi and sends occupancy and motion to an MQTT broker. Run one service instance per radar and give each radar a unique ID, such as `kitchen`. The process can run on a Zero 2 W or on the central Pi 4B.

## 1. Set up MQTT on the Pi 4B

Reuse an existing broker if you have one. For a new Mosquitto installation on Raspberry Pi OS:

```sh
sudo apt install mosquitto mosquitto-clients
sudo mosquitto_passwd -c /etc/mosquitto/habitatio.passwd habitatio
sudo chown root:mosquitto /etc/mosquitto/habitatio.passwd
sudo chmod 640 /etc/mosquitto/habitatio.passwd
```

Add the following to `/etc/mosquitto/conf.d/habitatio.conf` and restart Mosquitto with `sudo systemctl restart mosquitto`. This example uses plain MQTT on the LAN. Use an existing TLS listener or one configured with your local CA if you want to encrypt the credentials and sensor reports.

```conf
listener 1883
allow_anonymous false
password_file /etc/mosquitto/habitatio.passwd
```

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

Set the broker hostname and credentials in `[mqtt]`. For a TLS broker, set its port and `ca_file` to a PEM CA certificate accessible to the service. For BLE, replace the `[radar]` section with the following and use the actual MAC address and password.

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

On the Pi 4B, subscribe using your broker credentials.

```sh
read -rsp 'MQTT password: ' mqtt_password
mosquitto_sub -h localhost -u habitatio -P "$mqtt_password" -t 'presence/+/+' -v
unset mqtt_password
```

| Topic | Payload |
| --- | --- |
| `presence/kitchen/state` | `{"occupied": true, "moving": false}` for still presence, with different flag values for motion or vacancy |
| `presence/kitchen/availability` | `online` once a valid state has been published, or `offline` if radar reports stop, the service shuts down, or the broker publishes its Last Will |

State is sent at QoS 1 on change and every 15 seconds while reports are fresh. State is unretained, so a newly started subscriber should wait for a live reading. Availability is retained. The default radar timeout is 5 seconds. Use a subscriber timeout of 45 seconds with the default heartbeat. After reconnect, the publisher sends the current reading and discards any state changes that occurred during the outage.

Test moving, remaining still, and leaving the room. To test a radar disconnect on a wired installation, stop radar reporting or disconnect radar power with the Pi powered down, then boot the Pi without the radar. The availability topic should report `offline`. Stopping the service also exercises the graceful offline path.

## 5. Expose sensors to HomeKit

On the Pi 4B, install **Homebridge MQTTThing** and add the object from [homebridge-kitchen.json](examples/homebridge-kitchen.json) to Homebridge's `accessories` array with the correct broker credentials. The example uses MQTTThing's topic transformations, so edit the JSON directly. It exposes occupancy initially. To expose a second accessory for radar motion, duplicate the object with a different name, set `type` to `motionSensor`, rename `getOccupancyDetected` to `getMotionDetected`, and change the JSON field in that transformation to `moving`.

MQTTThing can report an accessory as unavailable, but the Apple Home display may take time to update. [home-assistant-kitchen.yaml](examples/home-assistant-kitchen.yaml) is an alternative consumer for rules that need a freshness timeout. Merge its `binary_sensor` entries under your existing `mqtt:` configuration.

For the kitchen, keep PIR as the switch-on trigger. Commission radar vacancy separately before replacing the fixed PIR off-timer. For radar-based switch-off, require continuous, fresh vacancy for 60 seconds and cancel the timer if occupancy returns, the PIR fires, or availability is lost. During an outage, use the PIR timer as the fallback.

## Development

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[ble]'
.venv/bin/python -m unittest discover -s tests -v
```

The [Hi-Link protocol reference](https://github.com/ncmreynolds/ld2410/blob/main/docs/HLK-LD2410C_protocol.md) describes the report frames and BLE authentication.
