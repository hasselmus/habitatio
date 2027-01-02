# Hub: log, view and tune all sensors

The hub is one service on the central Pi. It listens to the MQTT broker and finds
every Habitatio radar by itself. Nothing changes in the sensors, Homebridge or
Apple Home, and they keep working if the hub stops.

It gives you:

- **History.** When each room was vacant, still, moving or without data.
- **A web page** with live status and a timeline, for your phone or computer.
- **A live map** of your home, if you add a floor plan.
- **Motion sensors** over Matter next to the radars, if you have them.
- **Threshold suggestions** for ESP32 radars that lose people who sit or lie still.

## Install

Run this on the **Pi 4B**. It is safe to repeat if parts are already in place.

```sh
sudo apt install git python3-venv
[ -d "$HOME/habitatio" ] || git clone https://github.com/hasselmus/habitatio.git "$HOME/habitatio"
cd "$HOME/habitatio"
git switch main && git pull --ff-only
id -u habitatio >/dev/null 2>&1 || sudo useradd --system --user-group --no-create-home --shell /usr/sbin/nologin habitatio
[ -d /opt/habitatio ] || sudo python3 -m venv /opt/habitatio
sudo /opt/habitatio/bin/pip install '.[matter]'
sudo install -d -m 0750 -o root -g habitatio /etc/habitatio
sudo test -e /etc/habitatio/hub.toml || sudo install -m 0640 -o root -g habitatio examples/hub.toml /etc/habitatio/hub.toml
sudoedit /etc/habitatio/hub.toml
```

In the editor:

1. Under `[mqtt]`, replace `replace-me` with your existing MQTT password.
2. Under `[web]`, replace `replace-me` with a **new** password for the web page.
3. Under `[names]`, add a line for each sensor, such as `radar2 = "Living room"`.

Then start it:

```sh
sudo -u habitatio /opt/habitatio/bin/habitatio-hub --config /etc/habitatio/hub.toml --check-config
sudo install -m 0644 examples/habitatio-hub.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now habitatio-hub
journalctl -u habitatio-hub -n 20 --no-pager
```

The log should say `Connected to MQTT broker`. Open `http://pi.local:8095` and log in
as `habitatio` with the web password. Every sensor should appear within 15 seconds.

If the log says `Address already in use`, another program has port 8095. Set another
`port` under `[web]`, such as 8096, restart with `sudo systemctl restart habitatio-hub`
and use that port in the address.

The page shows when your home is empty, and the login is not encrypted. Keep it on
your home network and do not forward the port in your router.

## Read the timeline

**No data** means that the sensor, its radar or the hub was not working. It is never
counted as vacant.

On the longer ranges, each step of the timeline shows the most active state within
it, so that a short visit stays visible. The table below the timeline is exact.

## Remove an old sensor

The hub also lists names that it only knows from old messages on the MQTT broker, such
as a sensor that you have renamed. They show **No data** and **never heard from**.

Press **Remove** on the sensor's card. This deletes its recorded history, and its
old messages on the broker. The button appears when a sensor has been silent for an
hour. A sensor that is still in use comes back when it reports again, without its
earlier history.

## Tune still detection

This works for ESP32 radars. Mount the sensor where it will stay first.

1. Choose the sensor. Press **Measure empty room**, leave within 30 seconds and stay
   out for 2 minutes. Do this while your neighbours are at home, so that anything
   the radar sees through the wall is included.
2. Press **Measure someone still** and sit or lie still for 2 minutes in the place
   where the radar loses you.
3. Compare the two. The hub places each threshold just above the strongest signal
   from the empty room, and only changes a gate where the still person shows above
   that. If short gaps remain, it also suggests a longer vacancy delay. Gates beyond
   the radar's range setting are marked **out of range** and left alone.
4. Press **Apply to the radar** to send the changes. The radar stores them. The
   thresholds on the page update when the radar has confirmed them.

The page refuses to measure a sensor that is not sending the readings it needs, and
says what to check. Sensors that have been silent for an hour are not listed.

Nothing is changed in a radar unless you press that button. To go back, set the old
values [by hand](../esp32/README.md#change-settings-by-hand).

If the page says that settings alone cannot hold the person, move the radar closer
or change its angle.

The one thing the hub switches on by itself is the radars' gate details, which the
suggestions need. Set `gate_details = false` to stop that.

## Add a floor plan

With a floor plan, the page shows a map: rooms are coloured by what their sensors
report, and an arc shows how far away each radar sees someone.

You need an image of the plan and a file that says where things are. Start from the
commented [example](../examples/map.toml). Put both files in `/etc/habitatio`:

```sh
sudo install -m 0640 -o root -g habitatio map.toml plan.png /etc/habitatio/
```

In `/etc/habitatio/hub.toml`, remove the `#` before the `map` line, then restart with
`sudo systemctl restart habitatio-hub`. Restart again after each change to the map.

### Move sensors on the page

Press **Edit map** above the map. Nothing is stored until you press **Save**.

- **Sensors:** drag the marker to move a sensor. Drag the large handle to turn it and
  set its range, and the small one to set how wide it sees. You can also type exact
  values, add a sensor that is not on the map, or take one off.
- **Image:** choose **Plan image and scale**, then drag the image or change its size
  until the walls match the green room outlines. **Pixels per metre** sets how long a
  metre is on the map.

This changes only the drawing. To change what a radar detects, use its
[own settings](../esp32/README.md#change-settings-by-hand).

Room outlines, and which sensors belong to a room, are still set in `map.toml`. Saved
changes are kept in `/var/lib/habitatio-hub/map.json` and replace the sensor positions
and the scale in `map.toml`. **Use map.toml again** discards them.

Keep your own plan out of this repository if the repository is public.

## Add Matter motion sensors

The hub can read motion sensors that support Matter, directly or through a bridge
such as the Aqara Hub M2. They stay in the apps that they are in now.

**If [environment-logger](https://github.com/hasselmus/environment-logger) already
reads the same bridge on this Pi,** do not follow the steps below. Let it
[forward the motion sensors](https://github.com/hasselmus/environment-logger#forwarding-motion-sensors-to-mqtt)
instead. The hub finds them by itself under the IDs that you choose there, such as
`pir-hall`, and the `matter` line in `hub.toml` stays switched off.

Otherwise, install a Matter Server. This needs a
64-bit Raspberry Pi OS (`uname -m` prints `aarch64`), IPv6 on the Pi, and the Pi on
the same network as the bridge.

1. Install the [Matter Server](https://github.com/matter-js/matterjs-server), which
   talks Matter. Only programs on the Pi itself can reach it:

   ```sh
   sudo apt install docker.io
   sudo install -d -o 1000 -g 1000 /var/lib/matterjs-server
   sudo docker run -d --name matterjs-server --restart=unless-stopped \
     --network=host -e LISTEN_ADDRESS=127.0.0.1 \
     -v /var/lib/matterjs-server:/data ghcr.io/matter-js/matterjs-server:stable
   ```

2. In `/etc/habitatio/hub.toml`, remove the `#` before the `matter` line.
3. Get a pairing code. For an Aqara Hub M2, open its settings in the Aqara Home app
   and look for **Bind to Matter**. For a device that is already in Apple Home, open
   its settings there and choose **Turn On Pairing Mode**.
4. Pair it within a few minutes, with your code in place of this one:

   ```sh
   sudo -u habitatio /opt/habitatio/bin/habitatio-hub --config /etc/habitatio/hub.toml --pair 1234-567-8901
   sudo systemctl restart habitatio-hub
   ```

   It lists the sensors it found, such as `pir-1-2 (Hall motion)`. Use those IDs in
   `map.toml`, and under `[names]` if you want other names.

A motion sensor only notices movement, so the page says **No movement** rather than
vacant.

## Storage

Occupancy history is small and kept for good. Distances and signals, one row per
second and radar, are deleted after 30 days. Four radars need about 18 MB per day,
so about 550 MB in total. The hub writes to the SD card every 30 seconds to limit
wear, so a power cut can lose the last half minute.

The database is `/var/lib/habitatio-hub/hub.db`, in SQLite format.

## Update

```sh
cd "$HOME/habitatio" && git pull --ff-only
sudo /opt/habitatio/bin/pip install '.[matter]'
sudo systemctl restart habitatio-hub
```
