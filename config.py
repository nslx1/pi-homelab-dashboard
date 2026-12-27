"""Settings for the Pi homelab dashboard.

Edit this file, then restart the service:

    sudo systemctl restart pi-dashboard
"""

# --------------------------------------------------------------------------
# Rows under "Services"
# --------------------------------------------------------------------------
# "unit" is the systemd unit name, without ".service".
# Use a name that exists on your Pi:  systemctl list-units --type=service
# A name that does not exist shows as "Not installed" and does not count
# towards the pill at the top right.
# Add "user": True for a per-user service (systemctl --user).

SERVICES = [
    {"label": "Pi-hole", "unit": "pihole-FTL"},
    {"label": "Tailscale", "unit": "tailscaled"},
    {"label": "log2ram", "unit": "log2ram"},
    {"label": "Imposter Bot", "unit": "imposter-bot"},
]

# --------------------------------------------------------------------------
# Buttons under "Links"
# --------------------------------------------------------------------------

LINKS = [
    {"label": "Pi-hole", "url": "http://192.168.68.64/admin", "note": "Ad blocking"},
    {"label": "Router", "url": "http://192.168.68.1", "note": "Deco admin"},
    {"label": "Tailscale", "url": "https://login.tailscale.com/admin/machines", "note": "Remote access"},
]

# --------------------------------------------------------------------------
# Alert limits
# --------------------------------------------------------------------------
# An alert is raised when a value passes its limit.
# cpu, mem and disk are percent. temp is Celsius.

THRESHOLDS = {
    "cpu": 90,
    "mem": 90,
    "disk": 90,
    "temp": 75,
}

# --------------------------------------------------------------------------
# Minecraft server manager (the server runs on your main PC)
# --------------------------------------------------------------------------
# Open http://<pi>:8080/minecraft to start, stop and watch the server.
# The Pi only hosts the panel. Your PC runs the small agent program in the
# mc-agent folder (see README, section "Minecraft server manager").
#
# agent_url: the PC's address on your home network and the agent port.
#            On the PC run:  ipconfig   (look for IPv4 Address)
# token:     the same long random string as in mc-agent/config.json
# name:      shown at the top of the Minecraft panel

MINECRAFT = {
    "enabled": False,
    "agent_url": "http://192.168.68.8:8765",
    "token": "change-me-to-a-long-random-token",
    "name": "Main PC",
}

# --------------------------------------------------------------------------
# Login for the whole dashboard
# --------------------------------------------------------------------------
# Accounts: user name -> password and role.
#   "admin"   - everything: dashboard, Minecraft page, stop, console
#   "starter" - only the Minecraft page; can start and restart, nothing else
# Leave ACCOUNTS empty to use the old single PANEL_PASSWORD (user "admin").
# Leave PANEL_PASSWORD empty too for no login (LAN and tailnet only).

ACCOUNTS = {
    # "admin": {"password": "a long password", "role": "admin"},
    # "starter": {"password": "another long password", "role": "starter"},
}

PANEL_PASSWORD = ""

# --------------------------------------------------------------------------
# Alerts to Discord (optional)
# --------------------------------------------------------------------------
# Make a webhook in your Discord server (channel settings, Integrations,
# Webhooks, New Webhook) and paste the URL here. The dashboard then sends a
# message when a service on the Pi fails, when the PC agent is not answering,
# or when a Minecraft server stops on its own. Leave empty to turn it off.

DISCORD_WEBHOOK = ""

# --------------------------------------------------------------------------
# Pi-hole stats (optional)
# --------------------------------------------------------------------------
# PIHOLE_PASSWORD is your Pi-hole web password (or an app password from the
# Pi-hole settings page). With it the dashboard shows the query count and the
# blocked count. Leave empty to hide the numbers.

PIHOLE_URL = "http://127.0.0.1"
PIHOLE_PASSWORD = ""
