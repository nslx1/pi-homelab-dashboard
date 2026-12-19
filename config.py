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
