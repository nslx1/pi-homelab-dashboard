# Pi Homelab Dashboard

Small Flask dashboard for a Raspberry Pi. It shows CPU, RAM, storage,
temperature, uptime, network, service status, Minecraft server status,
recent alerts and quick links. An optional sign-in page and accounts protect
it when you publish it.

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
- `MINECRAFT` — the Minecraft panel (see below). Servers themselves are
  added on the panel, not in this file.
- `DISCORD_WEBHOOK` — optional. A Discord webhook URL for alert messages.
- `PIHOLE_URL` and `PIHOLE_PASSWORD` — optional. Pi-hole stats on the
  dashboard. Use the Pi-hole web password or an app password.
- `ACCOUNTS` — logins and what each one may do:

  ```python
  ACCOUNTS = {
      "admin":   {"password": "long password one", "role": "admin"},
      "starter": {"password": "long password two", "role": "starter"},
  }
  ```

  `admin` can do everything. `starter` can open only `/minecraft`, and can
  only start and restart the server. The old `PANEL_PASSWORD` still works
  for one `admin` login when `ACCOUNTS` is empty. With both empty there is
  no login at all.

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
- Show who is online (`x / max` players, names), uptime, MOTD, port and world.
- Start, stop and restart the server.
- Quick buttons: Save world, Clear weather, Set day, List players.
- Send a console command and read the last 200 log lines.
- Show the last error when a start fails.
- Track more than one server at once. With two or more servers, a grid of
  cards shows each server's state, players and RAM. Press a card to open its
  controls and console.
- Show live RAM and CPU use of the running server.
- Admin only: add a server with a .jar or .bat file, upload a new .jar or
  .bat to the selected server, and remove a server from the panel.
- Admin only: change the server name, memory, start file, command, port and
  start rules. Delete a .jar or .bat in the server folder. Back up the world.

A `starter` account sees the same page without Stop, the quick buttons, the
command box and the admin sections. It can pick another server card and start
or restart any tracked server. The server refuses the other actions for that account too.

The main dashboard also has a **Minecraft** section with one card per server.
Each card shows the state and the players. Press a card to open that server
on the panel.

### More servers and files (admin)

The agent keeps the server list in `servers.json` next to `agent.py`. The old
`server_dir` and `command` keys in `config.json` become the first server
(`main`).

To add a server, open **Add a server** on the Minecraft page. It has two steps:

1. **Choose a type** — *Java server (.jar)* runs with
   `java -Xms<memory>G -Xmx<memory>G -jar <file> nogui`; *Start script (.bat)*
   runs with `cmd /c <file>`; *Empty folder* makes the folder now so you can
   upload a file later.
2. **Name and file** — type a **server name** (for example `SMP`), pick the
   **server file** (not for an empty folder), and pick **memory** from the list
   (1 to 8 GB, used for a jar file). For a jar file, the hint text says that
   adding the server means you accept the **Minecraft EULA**. The agent then
   writes `eula.txt` with `eula=true` into the server folder. Without it, Paper
   stops at once with an EULA message.

Under **More options** you can also type a **server folder** (blank makes a new
folder `mc-agent/servers/<id>`; type a full path to use an existing folder) and
a **start command** (runs as it is and replaces the start file).

**Add a jar or bat file** under the console uploads a file to the selected
server's folder on the PC and makes it the start file for the next start. Use
it to move a server to a newer Paper jar, or to replace a broken `start.bat`.

**Remove this server from the panel** stops tracking the server. The files on
the PC stay. Stop the server before you remove it.

File rules: only `.jar` and `.bat` files, up to 300 MB each. The agent only
takes the file name, never a path. A `.bat` runs on your PC with your user
rights, so only give admin accounts to people you trust.

Check: add a second server with a jar, press Start on its card, and the
console fills with output. The dashboard shows two rows, one per server.

### Server settings, files and backups (admin)

- **Server settings** changes the name, start file, start command, memory,
  port, the start rules and the Minecraft EULA flag (writes `eula.txt`) of the
  selected server. Tick the EULA box there for a server that was added as an
  empty folder and got its jar later. A start command replaces
  the start file. Clear the command to use the start file again. The port is
  written to `server.properties` (do this while the server is stopped) and
  needs a restart to take effect.
- **Files for <server>** lists the .jar and .bat files in the folder. Delete
  removes a file from the PC. The current start file cannot be deleted;
  pick a different start file first.
- **Backups**: *Back up world now* saves the world, then zips the world
  folders (`<level>`, `<level>_nether`, `<level>_the_end`) into
  `mc-agent/backups/<id>/` on the PC. The newest 5 zips stay. The server can
  keep running. A big world takes a while; the list shows the new zip when
  it is done.
- **Live stats**: RAM and CPU come from the server process and its child
  processes on the PC. The first CPU value shows after the second refresh.
  A .bat file that starts Java is included because the agent sums the whole
  process tree.

### Start servers when the PC starts

Windows task scheduler runs the agent at logon by default. To run it at boot:

```bat
schtasks /Create /TN mc-agent /TR "C:\Python315\pythonw.exe C:\mc-agent\agent.py" /SC ONSTART /RU SYSTEM /RL HIGHEST /F
```

Run that in an administrator command prompt on the PC. `java` must be in the
machine PATH. Then set the two start rules per server under **Server
settings**: *start when the PC starts* and *start again if it crashes* (up to
3 tries in a row, 5 seconds apart).

Tick **After a PC restart only (not after an agent restart)** to start the
server only when Windows has started again. The agent compares the Windows
start time with the time it saved at its last start. If you only restart the
agent, the server stays off. The agent keeps that time in `last_boot.json`, in
the same folder as `agent.py`.

### Alerts to Discord

Set `DISCORD_WEBHOOK` in `config.py` to a webhook from your Discord server
(channel settings, Integrations, Webhooks, New Webhook). The dashboard sends
a message for:

- a problem on the Pi (CPU, RAM, storage, temperature, power, network, a
  service down) and when it clears,
- the PC agent not answering, and when it is back,
- a Minecraft server that stops on its own (a Stop or Restart from the panel
  is not reported).

A background task checks every 30 seconds, so messages arrive without opening
the page. The same text is not sent again within 5 minutes.

### Restart a service from the dashboard (admin)

Each row under **Services** has a *Restart* button for the admin. The
dashboard calls `sudo -n /usr/bin/systemctl restart <unit>`, so the Pi needs
one sudo rule. On the Pi:

```bash
sudo visudo -f /etc/sudoers.d/pi-dashboard
```

Add this line (one per unit in `SERVICES`):

```
pizero2w ALL=(root) NOPASSWD: /usr/bin/systemctl restart pihole-FTL, /usr/bin/systemctl restart tailscaled, /usr/bin/systemctl restart log2ram, /usr/bin/systemctl restart imposter-bot
```

Only units that are in `SERVICES` can be restarted. Services with
`"user": True` use `systemctl --user` and need no sudo.

The unit file has no `NoNewPrivileges=true` line on purpose: that line stops
`sudo` inside the service. The sudo rule above still allows only the listed
`systemctl restart` commands. After you change the unit file on the Pi, run
`sudo systemctl daemon-reload` and `sudo systemctl restart pi-dashboard`.

### Pi-hole stats

Set `PIHOLE_PASSWORD` in `config.py` to see the 24 hour query count, the
blocked count and the active clients. Make an app password on the Pi-hole
settings page if you do not want to store the web password. Without the
password the Pi-hole section shows a short note.

### Make the panel public (any browser, any network)

Tailscale Funnel gives the panel a public HTTPS address. Do these steps in
order.

1. On the Pi, set accounts in `config.py` (or one `PANEL_PASSWORD`):

   ```python
   ACCOUNTS = {
       "admin": {"password": "long password one", "role": "admin"},
   }
   ```

   Then run `sudo systemctl restart pi-dashboard`.

   **Check:** `curl -s -o /dev/null -w "%{http_code}\n"`
   `http://127.0.0.1:8080/minecraft` on the Pi prints `302`. A browser shows
   the sign-in page.

2. Turn on Funnel:

   ```bash
   sudo tailscale funnel --bg --https=443 8080
   ```

   The first time, Tailscale prints a link. Open the link and turn Funnel on
   for the Pi. Also turn on HTTPS Certificates on the DNS page of the admin
   console if they are off.

3. **Check:** `sudo tailscale funnel status` shows
   `https://zero2w.<your-tailnet>.ts.net` -> `127.0.0.1:8080`.

4. Open that address in any browser, on any network. You get the sign-in
   page. Log in with an account from `ACCOUNTS`. The Minecraft page is at
   `/minecraft`.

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
- With `ACCOUNTS` and `PANEL_PASSWORD` both empty the dashboard has no
  login. Keep it on your LAN or tailnet only, or set accounts before you
  publish it.
- To let friends join from outside, use playit.gg or port forwarding on the
  PC. This panel does not do that.
- Backups stay on the PC in `mc-agent/backups/<id>/`. Only the newest 5
  zips are kept (`keep_backups` in the agent `config.json`). They are not
  copied to the Pi.
- There is no restore button. To restore, stop the server, unzip a backup
  over the world folder on the PC, and start the server.

## Notes

- The page refreshes every 3 seconds from `/api/stats`. The monitor task
  checks alerts and the Minecraft agent every 30 seconds in the background.
- The Pi only hosts the page. The agent on the PC runs the servers, saves
  the files and makes the backups.
- The built-in Flask server is enough for one viewer on your LAN.
  Do not open the port to the internet. Use Tailscale.
- Alerts stay in memory only. A restart clears them.
