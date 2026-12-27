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

## Minecraft server manager

The page at `/minecraft` starts and stops a Minecraft server that runs on your
main PC. The Pi only hosts the page. Your PC runs a small agent program that
controls the server (folder `mc-agent`).

### On the PC

1. Install Java if it is not installed (`java -version`).
2. Copy the `mc-agent` folder to the PC, for example to `C:\mc-agent`.
3. In that folder, copy `config.example.json` to `config.json` and edit it:
   - `token` — a long random string. Make one with
     `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
   - `server_dir` — the folder with `server.jar` (use the full path).
   - `command` — the Java command that starts the server. Change `-Xmx4G` to
     fit your PC's RAM.
4. Start the agent: `python agent.py`. Allow it through Windows Firewall on
   private networks when Windows asks.
5. Find the PC's address: run `ipconfig` and read the IPv4 address, for
   example `192.168.68.20`.

To start the agent after you log in, add it to Task Scheduler with trigger
“At log on” and action `pythonw.exe C:\mc-agent\agent.py`.

### On the Pi

Edit `config.py`:

```python
MINECRAFT = {
    "enabled": True,
    "agent_url": "http://192.168.68.20:8765",
    "token": "the same token as on the PC",
    "name": "Main PC",
}
```

Then run `sudo systemctl restart pi-dashboard` and open
`http://zero2w:8080/minecraft`.

**Check:** the pill says **Offline** and the Start button is on. Press Start and
the console fills with the server output. The pill says **Starting**, then
**Online** when the server prints `Done`.

### What the page can do

- Show the state: Offline, Starting, Online, Stopping.
- Start, stop and restart the server.
- Show who is online (read from the `joined the game` log lines).
- Send a console command and read the last 200 log lines.

### Make the panel public (any browser, any network)

Tailscale Funnel gives the panel a public HTTPS address. Do these steps in
order.

1. On the Pi, set a long password in `config.py`:

   ```python
   PANEL_PASSWORD = "a long password you choose"
   ```

   Then run `sudo systemctl restart pi-dashboard`.

   **Check:** `curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/`
   on the Pi prints `401`. Without the password, your browser prints `401`.

2. Turn on Funnel:

   ```bash
   sudo tailscale funnel --bg --https=443 8080
   ```

   The first time, Tailscale prints a link. Open the link and turn Funnel on
   for the Pi. Also turn on HTTPS Certificates on the DNS page of the admin
   console if they are off.

3. **Check:** `sudo tailscale funnel status` shows
   `https://zero2w.<your-tailnet>.ts.net` -> `127.0.0.1:8080`.

4. Open that address in any browser, on any network. The browser asks for
   user `admin` and your password. The Minecraft page is at `/minecraft`.

5. To take it off the internet: `sudo tailscale funnel reset`.

Anyone with the link can open the login page. The password stops strangers
from pressing the buttons. If you later put Vaultwarden on port 443, move the
panel to `--https=8443`.

### Limits

- The Pi must reach the PC on your home network. Use the PC's LAN address
  (`192.168.x.x`). A Tailscale address works only if Tailscale also runs on
  the PC.
- The token protects the agent port. Use a long token. Do not open port 8765
  on your router.
- Start, stop, restart and console commands need the request to come from the
  panel. A post from another web page is refused (HTTP 403), so a page open in
  another tab cannot press the buttons.
- With `PANEL_PASSWORD` empty the dashboard has no login. Keep it on your
  LAN or tailnet only, or set the password before you publish it.
- To let friends join from outside, use playit.gg or port forwarding on the
  PC. This panel does not do that.

## Notes

- The page refreshes every 3 seconds from `/api/stats`.
- The built-in Flask server is enough for one viewer on your LAN.
  Do not open the port to the internet. Use Tailscale.
- Alerts stay in memory only. A restart clears them.
