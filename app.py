"""Small Flask dashboard for a Raspberry Pi homelab.

Run on the Pi:   DASH_HOST=0.0.0.0 python3 app.py
Open on the Pi:  http://127.0.0.1:8080
"""

from __future__ import annotations

import hmac
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import psutil
from flask import Flask, Response, jsonify, render_template, request

app = Flask(__name__)

# --------------------------------------------------------------------------
# Settings you may want to change
# --------------------------------------------------------------------------

# Add "user": True to an entry to read it from `systemctl --user` instead of
# the system-wide `systemctl`.
DEFAULT_SERVICES = [
    {"label": "Pi-hole", "unit": "pihole-FTL"},
    {"label": "Tailscale", "unit": "tailscaled"},
    {"label": "log2ram", "unit": "log2ram"},
    {"label": "Imposter Bot", "unit": "imposter-bot"},
]

DEFAULT_LINKS = [
    {"label": "Pi-hole", "url": "http://192.168.68.64/admin", "note": "Ad blocking"},
    {"label": "Router", "url": "http://192.168.68.1", "note": "Deco admin"},
    {"label": "Tailscale", "url": "https://login.tailscale.com/admin/machines", "note": "Remote access"},
]

DEFAULT_THRESHOLDS = {"cpu": 90, "mem": 90, "disk": 90, "temp": 75}

# The Minecraft panel on /minecraft talks to the agent program on the main PC.
DEFAULT_MINECRAFT = {
    "enabled": False,
    "agent_url": "",
    "token": "",
    "name": "Main PC",
}


DEFAULT_PANEL_PASSWORD = ""  # empty = no login (LAN and Tailscale only)


def load_config() -> tuple[list, list, dict, dict, str]:
    """Read config.py next to this file. Use the defaults if it is missing."""
    try:
        import config as user_config
    except ImportError:
        return DEFAULT_SERVICES, DEFAULT_LINKS, DEFAULT_THRESHOLDS, DEFAULT_MINECRAFT, DEFAULT_PANEL_PASSWORD
    return (
        getattr(user_config, "SERVICES", DEFAULT_SERVICES),
        getattr(user_config, "LINKS", DEFAULT_LINKS),
        getattr(user_config, "THRESHOLDS", DEFAULT_THRESHOLDS),
        {**DEFAULT_MINECRAFT, **getattr(user_config, "MINECRAFT", {})},
        str(getattr(user_config, "PANEL_PASSWORD", DEFAULT_PANEL_PASSWORD) or ""),
    )


SERVICES, LINKS, THRESHOLDS, MINECRAFT, PANEL_PASSWORD = load_config()

DISK_PATH = "/" if os.name == "posix" else "C:\\"

CACHE_SECONDS = 2.0
_cache = {"ts": 0.0, "data": None}
_cache_lock = threading.Lock()

ALERT_HISTORY: deque = deque(maxlen=12)
_alert_state: dict[str, bool] = {}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def gb(value: int) -> float:
    return round(value / (1024 ** 3), 1)


def fmt_uptime(seconds: float) -> str:
    minutes = int(seconds // 60)
    days, minutes = divmod(minutes, 60 * 24)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def read_temp() -> float | None:
    """Return the CPU temperature in Celsius, or None."""
    try:
        temps = psutil.sensors_temperatures()
    except (AttributeError, OSError):
        temps = None
    if temps:
        for name in ("cpu_thermal", "soc_thermal", "coretemp", "acpitz"):
            if temps.get(name):
                return round(float(temps[name][0].current), 1)
        for entries in temps.values():
            if entries:
                return round(float(entries[0].current), 1)
    # Fallback for Raspberry Pi OS without psutil sensor support
    try:
        with open("/sys/class/thermal/thermal_zone0/temp", encoding="utf-8") as handle:
            return round(int(handle.read().strip()) / 1000.0, 1)
    except (OSError, ValueError):
        return None


def read_throttled() -> str | None:
    """Return the vcgencmd throttled value, for example '0x0'."""
    if not shutil.which("vcgencmd"):
        return None
    try:
        out = subprocess.run(
            ["vcgencmd", "get_throttled"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        return out.stdout.strip().split("=")[-1] or None
    except (OSError, subprocess.SubprocessError):
        return None


def read_service(unit: str, user: bool = False) -> dict:
    """Return the systemd load state and active state of a unit.

    LoadState is 'loaded' for a unit that exists and 'not-found' for a name
    that is not installed on this machine. With user=True, read the unit from
    the dashboard user's own systemd manager (`systemctl --user`).
    """
    if not shutil.which("systemctl"):
        return {"load": None, "active": "unknown"}
    cmd = ["systemctl"]
    env = None
    if user:
        cmd.append("--user")
        env = os.environ.copy()
        env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    cmd += ["show", "-p", "LoadState", "-p", "ActiveState", "--no-pager", unit]
    try:
        out = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=2,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return {"load": None, "active": "unknown"}

    load = None
    active = "unknown"
    for line in out.stdout.splitlines():
        key, _, value = line.partition("=")
        value = value.strip()
        if key == "LoadState":
            load = value
        elif key == "ActiveState":
            active = value or "unknown"
    return {"load": load, "active": active}


def read_network() -> dict:
    """Test real connectivity with a TCP connect, not a ping."""
    for host in ("1.1.1.1", "8.8.8.8"):
        started = time.monotonic()
        try:
            with socket.create_connection((host, 53), timeout=1.5):
                ms = round((time.monotonic() - started) * 1000)
                return {"online": True, "ms": ms, "ip": local_ip()}
        except OSError:
            continue
    return {"online": False, "ms": None, "ip": local_ip()}


def local_ip() -> str | None:
    try:
        for name, addrs in psutil.net_if_addrs().items():
            if name.startswith("lo"):
                continue
            for addr in addrs:
                if addr.family == socket.AF_INET and not addr.address.startswith("127."):
                    if name.startswith(("wlan", "en", "eth", "Ethernet", "Wi-Fi")):
                        return addr.address
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("1.1.1.1", 53))
            return sock.getsockname()[0]
    except OSError:
        return None


# --------------------------------------------------------------------------
# Alerts
# --------------------------------------------------------------------------


def update_alerts(checks: dict[str, tuple[bool, str, str]]) -> list[dict]:
    """Keep a short history. One entry when a problem starts, one when it clears.

    checks maps a key to (is_problem, level, message).
    """
    for key, (is_problem, level, message) in checks.items():
        was = _alert_state.get(key, False)
        if is_problem and not was:
            ALERT_HISTORY.append(
                {"time": datetime.now().strftime("%H:%M"), "level": level, "message": message}
            )
        elif not is_problem and was:
            ALERT_HISTORY.append(
                {"time": datetime.now().strftime("%H:%M"), "level": "ok", "message": f"Cleared: {message}"}
            )
        _alert_state[key] = is_problem
    return list(reversed(ALERT_HISTORY))[:8]


# --------------------------------------------------------------------------
# Collect everything
# --------------------------------------------------------------------------


def collect() -> dict:
    cpu_pct = psutil.cpu_percent(interval=None)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage(DISK_PATH)
    temp = read_temp()
    throttled = read_throttled()
    net = read_network()

    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {
            index: pool.submit(read_service, entry["unit"], entry.get("user", False))
            for index, entry in enumerate(SERVICES)
        }
        unit_info = {index: job.result() for index, job in jobs.items()}

    services = []
    for index, entry in enumerate(SERVICES):
        info = unit_info[index]
        state = "not-installed" if info["load"] == "not-found" else info["active"]
        services.append({"label": entry["label"], "unit": entry["unit"], "state": state})

    checks: dict[str, tuple[bool, str, str]] = {}
    if net["online"]:
        checks["net"] = (False, "ok", "Network is back")
    else:
        checks["net"] = (True, "crit", "No internet connection")

    if cpu_pct > THRESHOLDS["cpu"]:
        checks["cpu"] = (True, "warn", f"CPU at {cpu_pct:.0f}%")
    else:
        checks["cpu"] = (False, "ok", f"CPU at {cpu_pct:.0f}%")

    if mem.percent > THRESHOLDS["mem"]:
        checks["mem"] = (True, "warn", f"RAM at {mem.percent:.0f}%")
    else:
        checks["mem"] = (False, "ok", f"RAM at {mem.percent:.0f}%")

    if disk.percent > THRESHOLDS["disk"]:
        checks["disk"] = (True, "crit", f"Storage at {disk.percent:.0f}%")
    else:
        checks["disk"] = (False, "ok", f"Storage at {disk.percent:.0f}%")

    if temp is not None:
        if temp > THRESHOLDS["temp"]:
            checks["temp"] = (True, "crit", f"Temperature at {temp:.1f}C")
        else:
            checks["temp"] = (False, "ok", f"Temperature at {temp:.1f}C")

    if throttled and throttled.lower() not in ("0x0", "0"):
        checks["power"] = (True, "crit", f"Power problem, throttled={throttled}")
    else:
        checks["power"] = (False, "ok", "Power is stable")

    for index, entry in enumerate(services):
        source = SERVICES[index]
        key = f"svc:{'user:' if source.get('user') else ''}{entry['unit']}"
        if entry["state"] == "not-installed":
            checks[key] = (False, "ok", f"{entry['label']} is not installed")
        elif entry["state"] in ("inactive", "failed", "deactivating", "dead"):
            checks[key] = (True, "crit", f"{entry['label']} is {entry['state']}")
        else:
            checks[key] = (False, "ok", f"{entry['label']} is up")

    alerts = update_alerts(checks)

    down = [
        entry["label"]
        for entry in services
        if entry["state"] not in ("active", "activating", "unknown", "not-installed")
    ]
    if not net["online"]:
        overall = "offline"
    elif down:
        overall = "degraded"
    else:
        overall = "online"

    return {
        "host": socket.gethostname(),
        "time": datetime.now().strftime("%H:%M:%S"),
        "overall": overall,
        "cpu": {"pct": round(cpu_pct, 0), "cores": psutil.cpu_count(), "load": round(os.getloadavg()[0], 2) if hasattr(os, "getloadavg") else None},
        "mem": {"pct": round(mem.percent, 0), "used_gb": gb(mem.used), "total_gb": gb(mem.total)},
        "disk": {"pct": round(disk.percent, 0), "used_gb": gb(disk.used), "total_gb": gb(disk.total), "free_gb": gb(disk.free)},
        "temp": temp,
        "throttled": throttled,
        "uptime": fmt_uptime(time.time() - psutil.boot_time()),
        "net": net,
        "services": services,
        "alerts": alerts,
        "down": down,
    }


def stats() -> dict:
    with _cache_lock:
        now = time.monotonic()
        if _cache["data"] is not None and now - _cache["ts"] < CACHE_SECONDS:
            return _cache["data"]
        data = collect()
        _cache.update(ts=now, data=data)
        return data


# --------------------------------------------------------------------------
# Minecraft server manager (agent on the main PC)
# --------------------------------------------------------------------------


def mc_configured() -> bool:
    return bool(MINECRAFT.get("enabled") and MINECRAFT.get("agent_url"))


def mc_request(path: str, payload: dict | None = None, timeout: float = 5.0) -> dict:
    """Call the Minecraft agent on the PC. Return {'ok': bool, ...}."""
    if not mc_configured():
        return {"ok": False, "error": "not-configured", "message": "Minecraft is not set up in config.py."}
    url = str(MINECRAFT["agent_url"]).rstrip("/") + path
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="GET" if data is None else "POST")
    req.add_header("X-Agent-Token", str(MINECRAFT.get("token", "")))
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return {"ok": True, "data": json.loads(response.read().decode("utf-8"))}
    except urllib.error.HTTPError as err:
        message = ""
        try:
            body = json.loads(err.read().decode("utf-8"))
            message = body.get("error") or body.get("message") or ""
        except (ValueError, OSError):
            pass
        return {
            "ok": False,
            "error": f"http-{err.code}",
            "status": err.code,
            "message": message or f"The agent returned HTTP {err.code}.",
        }
    except (urllib.error.URLError, OSError, ValueError) as err:
        return {"ok": False, "error": "unreachable", "message": f"Cannot reach the agent: {err}"}


@app.before_request
def require_password():
    """Ask for the panel password when PANEL_PASSWORD is set in config.py."""
    if not PANEL_PASSWORD:
        return None
    auth = request.authorization
    if (
        auth
        and hmac.compare_digest(str(auth.username or ""), "admin")
        and hmac.compare_digest(str(auth.password or ""), PANEL_PASSWORD)
    ):
        return None
    return Response(
        "Login required.\n",
        401,
        {"WWW-Authenticate": 'Basic realm="Homelab", charset="UTF-8"'},
    )


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------


@app.route("/")
def index():
    return render_template("index.html", services=SERVICES, links=LINKS)


@app.route("/api/stats")
def api_stats():
    return jsonify(stats())


@app.route("/minecraft")
def minecraft():
    return render_template("minecraft.html", mc=MINECRAFT)


@app.route("/minecraft/api/status")
def minecraft_status():
    name = MINECRAFT.get("name", "Main PC")
    if not mc_configured():
        return jsonify({"configured": False, "name": name, "state": "not-configured"})
    result = mc_request("/status", timeout=3)
    if not result["ok"]:
        return jsonify({"configured": True, "name": name, "state": "agent-offline", "message": result.get("message", "")})
    return jsonify({"configured": True, "name": name, **result["data"]})


@app.route("/minecraft/api/logs")
def minecraft_logs():
    result = mc_request("/logs?lines=200", timeout=3)
    if not result["ok"]:
        return jsonify({"ok": False, "lines": [], "message": result.get("message", "")})
    return jsonify({"ok": True, "lines": result["data"].get("lines", [])})


PANEL_HEADER = "X-Requested-With"
PANEL_HEADER_VALUE = "minecraft-panel"


def mc_from_panel() -> bool:
    """Reject action POSTs that a browser sends from another web page.

    The panel's JavaScript adds a custom header. A page on another site cannot
    add that header without a CORS preflight, which this app does not allow.
    When the browser sends an Origin header, it must also match our own host.
    """
    if request.headers.get(PANEL_HEADER) != PANEL_HEADER_VALUE:
        return False
    origin = request.headers.get("Origin")
    if origin and origin not in (f"http://{request.host}", f"https://{request.host}"):
        return False
    return True


@app.route("/minecraft/api/<action>", methods=["POST"])
def minecraft_action(action: str):
    if action not in ("start", "stop", "restart", "command"):
        return jsonify({"ok": False, "message": "Unknown action."}), 404
    if not mc_from_panel():
        return jsonify({"ok": False, "message": "Request rejected. Use the buttons on the Minecraft panel."}), 403
    payload: dict = {}
    if action == "command":
        body = request.get_json(silent=True) or {}
        payload = {"command": str(body.get("command", ""))}
    result = mc_request(f"/{action}", payload=payload, timeout=10)
    if not result["ok"]:
        code = 409 if result.get("status") == 409 else 502
        return jsonify({"ok": False, "message": result.get("message", "The agent is not reachable.")}), code
    data = result["data"]
    ok = bool(data.get("ok", True))
    return jsonify({"ok": ok, "message": data.get("message", ""), "state": data.get("state", "")}), (200 if ok else 409)


if __name__ == "__main__":
    host = os.environ.get("DASH_HOST", "127.0.0.1")
    port = int(os.environ.get("DASH_PORT", "8080"))
    app.run(host=host, port=port, debug=False)
