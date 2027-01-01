# Hub: log, view and tune all sensors

The hub is one service on the central Pi. It listens to the MQTT broker and finds
every Habitatio radar by itself. Nothing changes in the sensors, Homebridge or
Apple Home, and they keep working if the hub stops.

It gives you:

- **History.** When each room was vacant, still, moving or without data.
- **A web page** with live status and a timeline, for your phone or computer.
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
sudo /opt/habitatio/bin/pip install .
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

The log should say `Connected to MQTT broker`. Open `http://pi.local:8090` and log in
as `habitatio` with the web password. Every sensor should appear within 15 seconds.

The page shows when your home is empty, and the login is not encrypted. Keep it on
your home network and do not forward the port in your router.

## Read the timeline

**No data** means that the sensor, its radar or the hub was not working. It is never
counted as vacant.

On the longer ranges, each step of the timeline shows the most active state within
it, so that a short visit stays visible. The table below the timeline is exact.

## Tune still detection

This works for ESP32 radars. Mount the sensor where it will stay first.

1. Choose the sensor. Press **Measure empty room**, leave within 30 seconds and stay
   out for 2 minutes. Do this while your neighbours are at home, so that anything
   the radar sees through the wall is included.
2. Press **Measure someone still** and sit or lie still for 2 minutes in the place
   where the radar loses you.
3. Compare the two. The hub places each threshold just above the strongest signal
   from the empty room, and only changes a gate where the still person shows above
   that. If short gaps remain, it also suggests a longer vacancy delay.
4. Press **Apply to the radar** to send the changes. The radar stores them. The
   thresholds on the page update when the radar has confirmed them.

Nothing is changed in a radar unless you press that button. To go back, set the old
values [by hand](../esp32/README.md#change-settings-by-hand).

If the page says that settings alone cannot hold the person, move the radar closer
or change its angle.

The one thing the hub switches on by itself is the radars' gate details, which the
suggestions need. Set `gate_details = false` to stop that.

## Storage

Occupancy history is small and kept for good. Distances and signals, one row per
second and radar, are deleted after 30 days. Four radars need about 18 MB per day,
so about 550 MB in total. The hub writes to the SD card every 30 seconds to limit
wear, so a power cut can lose the last half minute.

The database is `/var/lib/habitatio-hub/hub.db`, in SQLite format.

## Update

```sh
cd "$HOME/habitatio" && git pull --ff-only
sudo /opt/habitatio/bin/pip install --force-reinstall --no-deps .
sudo systemctl restart habitatio-hub
```
