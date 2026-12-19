# Pi Homelab Dashboard

Small Flask dashboard for a Raspberry Pi. It shows CPU, RAM, storage,
temperature, uptime, network, service status, recent alerts and quick links.

Tested on Raspberry Pi OS. Works on any Linux with `psutil`.

## Install on the Pi

```bash
sudo apt install -y python3-venv git
cd ~
git clone https://github.com/nslx1/pi-homelab-dashboard.git
cd pi-homelab-dashboard
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

Try it first:

```bash
DASH_HOST=0.0.0.0 ./venv/bin/python app.py
```

Open `http://<pi-ip>:8080`.

## Run it at boot

```bash
sudo cp pi-dashboard.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now pi-dashboard
systemctl status pi-dashboard --no-pager
```

The unit expects the folder `/home/pizero2w/pi-homelab-dashboard` and the user
`pizero2w`. Edit those two paths in `pi-dashboard.service` if yours differ, then
run `sudo systemctl daemon-reload` and `sudo systemctl restart pi-dashboard`.
Check the log with `journalctl -u pi-dashboard -n 30 --no-pager`.

## Change the settings

Edit `config.py`, not `app.py`. Then restart:

```bash
sudo systemctl restart pi-dashboard
```

- `SERVICES` — the rows under *Services*. Use real systemd unit names
  (`systemctl list-units --type=service`). Add `"user": True` for a per-user
  service that runs under `systemctl --user`.
- `LINKS` — the buttons at the bottom of the page.
- `THRESHOLDS` — the limits that raise an alert.

A service name that does not exist on the Pi shows as **Not installed** and
does not make the pill say **Degraded**. Only a real unit that is stopped or
failed does that.

## Notes

- The page refreshes every 3 seconds from `/api/stats`.
- The built-in Flask server is enough for one viewer on your LAN.
  Do not open the port to the internet. Use Tailscale.
- Alerts stay in memory only. A restart clears them.
