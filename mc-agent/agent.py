"""Minecraft server agent for the main PC.

The Pi dashboard sends HTTP requests to this small server. It runs one or more
Minecraft servers, sends console commands, stores uploaded start files
(a .jar or .bat) and reports the state of each server.

Run on the PC:   python agent.py
Settings file:   config.json (next to this file)
Server list:     servers.json (made and kept by this agent)

Only the Python standard library is used. Python 3.9 or newer.
"""

from __future__ import annotations

import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE, "config.json")
SERVERS_PATH = os.path.join(BASE, "servers.json")

DEFAULTS = {
    "bind": "0.0.0.0",
    "port": 8765,
    "token": "",
    "server_dir": "server",
    "command": ["java", "-Xmx4G", "-Xms2G", "-jar", "server.jar", "nogui"],
    "stop_timeout": 30,
    "log_lines": 500,
    "max_upload_mb": 300,
    "servers": [],
}

# "Done (3.512s)! For help, type \"help\""
DONE_RE = re.compile(r"Done \([0-9.]+s\)!")
# "[12:00:00] [Server thread/INFO]: Steve joined the game"
JOIN_RE = re.compile(r"(?:^|\]: )([A-Za-z0-9_]{1,16}) joined the game")
LEAVE_RE = re.compile(r"(?:^|\]: )([A-Za-z0-9_]{1,16}) left the game")

BAD_TOKENS = ("", "change-me", "change-me-to-a-long-random-token")

ALLOWED_FILES = (".jar", ".bat")
NAME_MAX = 40


def load_config() -> dict:
    config = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as handle:
            config.update(json.load(handle))
    return config


def split_command(text: str) -> list[str]:
    """Split a command line into parts. Double quotes keep spaces together."""
    parts: list[str] = []
    cur = ""
    quote = ""
    for ch in str(text or ""):
        if quote:
            if ch == quote:
                quote = ""
            else:
                cur += ch
        elif ch in "\"'":
            quote = ch
        elif ch.isspace():
            if cur:
                parts.append(cur)
                cur = ""
        else:
            cur += ch
    if cur:
        parts.append(cur)
    return parts


def normalize_id(text: str) -> str:
    """Make a short id for a server: lower-case letters, digits and '-'."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return (slug or "server")[:40]


def normalize_entry(item: dict) -> dict:
    entry = dict(item or {})
    entry["id"] = normalize_id(entry.get("id") or entry.get("name") or "server")
    entry["name"] = str(entry.get("name") or entry["id"])[:NAME_MAX]
    entry["dir"] = str(entry.get("dir") or os.path.join("servers", entry["id"]))
    entry["file"] = str(entry.get("file") or "")
    command = entry.get("command")
    if isinstance(command, str):
        command = split_command(command)
    entry["command"] = [str(part) for part in command] if command else None
    try:
        entry["memory_gb"] = float(entry.get("memory_gb") or 2)
    except (TypeError, ValueError):
        entry["memory_gb"] = 2.0
    return entry


def seed_entries(cfg: dict) -> list[dict]:
    """Build the first server list from config.json."""
    if isinstance(cfg.get("servers"), list) and cfg["servers"]:
        return [normalize_entry(item) for item in cfg["servers"] if isinstance(item, dict)]
    if cfg.get("server_dir") or cfg.get("command"):
        folder = str(cfg.get("server_dir", "server"))
        name = str(cfg.get("name") or os.path.basename(folder.rstrip("/\\")) or "Main server")
        entry: dict = {"id": normalize_id(cfg.get("id") or "main"), "name": name, "dir": folder}
        if cfg.get("command"):
            entry["command"] = cfg["command"]
        return [normalize_entry(entry)]
    return []


class MCServer:
    """Owns one Minecraft server process and its state."""

    def __init__(self, cfg: dict, entry: dict):
        self.cfg = cfg
        self.entry = entry
        self.lock = threading.RLock()
        self.proc: subprocess.Popen | None = None
        self.state = "offline"
        self.state_since = time.time()
        self.players: list[str] = []
        self.last_error: str | None = None
        self.logs: deque[str] = deque(maxlen=int(cfg.get("log_lines", 500)))
        self._info: dict | None = None
        self._info_mtime: float | None = None

    # -- helpers ----------------------------------------------------------

    @property
    def id(self) -> str:
        return self.entry["id"]

    @property
    def name(self) -> str:
        return self.entry["name"]

    def _set_state(self, state: str) -> None:
        self.state = state
        self.state_since = time.time()

    def _add_log(self, line: str) -> None:
        self.logs.append(line)

    def _server_dir(self) -> str:
        folder = str(self.entry.get("dir", "server"))
        if not os.path.isabs(folder):
            folder = os.path.join(BASE, folder)
        return folder

    def command_list(self) -> list[str]:
        """The command that starts this server, built from its start file."""
        command = self.entry.get("command")
        if command:
            return [str(part) for part in command]
        file_name = str(self.entry.get("file") or "")
        if not file_name:
            return []
        if file_name.lower().endswith(".bat"):
            # ".\\" makes cmd look in the server folder, not only in PATH.
            return ["cmd", "/c", ".\\" + file_name]
        if file_name.lower().endswith(".jar"):
            mem = self.entry.get("memory_gb") or 2
            try:
                mem_txt = f"{float(mem):g}G"
            except (TypeError, ValueError):
                mem_txt = "2G"
            return ["java", f"-Xms{mem_txt}", f"-Xmx{mem_txt}", "-jar", file_name, "nogui"]
        return []

    def server_info(self) -> dict:
        """Read server.properties: MOTD, max players, port, level name."""
        path = os.path.join(self._server_dir(), "server.properties")
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return {}
        if self._info is not None and self._info_mtime == mtime:
            return self._info
        props: dict[str, str] = {}
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, _, value = line.partition("=")
                    props[key.strip()] = value.strip()
        except OSError:
            return {}
        motd = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), props.get("motd", ""))
        info: dict = {"motd": motd, "level_name": props.get("level-name", "")}
        for key, name in (("max-players", "max_players"), ("server-port", "port")):
            try:
                info[name] = int(props.get(key, ""))
            except ValueError:
                info[name] = None
        self._info = info
        self._info_mtime = mtime
        return info

    # -- queries ----------------------------------------------------------

    def status(self) -> dict:
        with self.lock:
            info = self.server_info()
            command = self.command_list()
            return {
                "id": self.id,
                "name": self.name,
                "dir": self._server_dir(),
                "file": str(self.entry.get("file") or ""),
                "command": " ".join(command),
                "can_start": bool(command),
                "memory_gb": self.entry.get("memory_gb"),
                "state": self.state,
                "since": round(self.state_since),
                "players": list(self.players),
                "player_count": len(self.players),
                "pid": self.proc.pid if self.proc else None,
                "last_error": self.last_error,
                "motd": info.get("motd", ""),
                "max_players": info.get("max_players"),
                "port": info.get("port"),
                "level_name": info.get("level_name", ""),
            }

    def tail(self, count: int) -> list[str]:
        with self.lock:
            lines = list(self.logs)
        return lines[-count:] if count > 0 else lines

    # -- files ------------------------------------------------------------

    def save_file(self, file_name: str, source: str, replace) -> tuple[bool, str]:
        """Move an uploaded start file into the server folder and use it."""
        folder = self._server_dir()
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as err:
            return False, f"Cannot make the server folder: {err}"
        dest = os.path.join(folder, file_name)
        try:
            replace(source, dest)
        except OSError as err:
            return False, f"Cannot save the file: {err}"
        with self.lock:
            old = self.command_list()
            if not self.entry.get("memory_gb"):
                match = re.search(r"-Xmx(\d+(?:\.\d+)?)G", " ".join(old))
                if match:
                    self.entry["memory_gb"] = float(match.group(1))
            self.entry["file"] = file_name
            self.entry["command"] = None
            self.last_error = None
        return True, f"Saved {file_name}. It is now the start file."

    # -- actions ----------------------------------------------------------

    def start(self) -> tuple[bool, str]:
        with self.lock:
            if self.proc and self.proc.poll() is None:
                return False, "The server is already running."

            command = self.command_list()
            if not command:
                return False, "This server has no start file yet. Add a .jar or .bat file first."

            folder = self._server_dir()
            if not os.path.isdir(folder):
                return False, f"Server folder not found: {folder}"

            program = command[0]
            if os.path.sep not in program and shutil.which(program) is None:
                return False, f"Cannot find '{program}'. Install Java or edit the start command."

            try:
                proc = subprocess.Popen(
                    command,
                    cwd=folder,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                )
            except OSError as err:
                self.last_error = f"Could not start the server: {err}"
                return False, self.last_error

            self.proc = proc
            self.players = []
            self.logs.clear()
            self.last_error = None
            self._set_state("starting")
            threading.Thread(target=self._reader, args=(proc,), daemon=True).start()
            return True, "Starting the server."

    def _reader(self, proc: subprocess.Popen) -> None:
        try:
            for raw in proc.stdout:
                line = raw.rstrip("\r\n")
                if not line:
                    continue
                self._add_log(line)
                with self.lock:
                    if self.state == "starting" and DONE_RE.search(line):
                        self._set_state("online")
                    match = JOIN_RE.search(line)
                    if match and match.group(1) not in self.players:
                        self.players.append(match.group(1))
                    match = LEAVE_RE.search(line)
                    if match and match.group(1) in self.players:
                        self.players.remove(match.group(1))
        except (OSError, ValueError):
            pass

        code = proc.wait()
        with self.lock:
            if self.proc is proc:
                self.proc = None
                self.players = []
                if self.state == "stopping":
                    self._add_log("--- server stopped ---")
                elif self.state == "starting":
                    self.last_error = "The server stopped before it was ready. Check the console."
                    self._add_log("--- server stopped before it was ready ---")
                elif code not in (0, None):
                    self.last_error = f"The server exited with code {code}. Check the console."
                self._set_state("offline")

    def stop(self) -> tuple[bool, str]:
        with self.lock:
            proc = self.proc
            if not proc or proc.poll() is not None:
                return False, "The server is not running."
            self._set_state("stopping")
            try:
                proc.stdin.write("stop\n")
                proc.stdin.flush()
            except (OSError, ValueError):
                pass
            timeout = float(self.cfg.get("stop_timeout", 30))

        def force_kill() -> None:
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                with self.lock:
                    self.last_error = "The server did not stop in time. It was force stopped."
                    self._add_log("--- server did not stop in time, force stopped ---")
                proc.kill()

        threading.Thread(target=force_kill, daemon=True).start()
        return True, "Stopping the server."

    def restart(self) -> tuple[bool, str]:
        with self.lock:
            proc = self.proc
        if not proc or proc.poll() is not None:
            return self.start()

        ok, message = self.stop()
        if not ok:
            return ok, message
        timeout = float(self.cfg.get("stop_timeout", 30)) + 5

        def start_again() -> None:
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                pass
            time.sleep(1.0)
            self.start()

        threading.Thread(target=start_again, daemon=True).start()
        return True, "Restarting the server."

    def command(self, text: str) -> tuple[bool, str]:
        text = " ".join(str(text or "").split())
        if not text:
            return False, "Type a command first."
        with self.lock:
            proc = self.proc
            if not proc or proc.poll() is not None:
                return False, "The server is not running."
            try:
                proc.stdin.write(text + "\n")
                proc.stdin.flush()
            except (OSError, ValueError) as err:
                return False, f"Could not send the command: {err}"
        return True, "Command sent."


class Manager:
    """The list of servers. It is kept in servers.json next to the agent."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.servers: list[MCServer] = []
        self.load()

    def load(self) -> None:
        entries = None
        if os.path.exists(SERVERS_PATH):
            try:
                with open(SERVERS_PATH, encoding="utf-8") as handle:
                    data = json.load(handle)
                entries = data.get("servers") if isinstance(data, dict) else data
            except (OSError, ValueError):
                entries = None
        if not isinstance(entries, list):
            entries = seed_entries(self.cfg)
            self.servers = [MCServer(self.cfg, entry) for entry in entries]
            self.save()
            return
        for item in entries:
            if isinstance(item, dict):
                self.servers.append(MCServer(self.cfg, normalize_entry(item)))

    def save(self) -> None:
        data = {"servers": [server.entry for server in self.servers]}
        temp = SERVERS_PATH + ".tmp"
        try:
            with open(temp, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
            os.replace(temp, SERVERS_PATH)
        except OSError as err:
            sys.stdout.write(f"Cannot write servers.json: {err}\n")

    def list(self) -> list[MCServer]:
        with self.lock:
            return list(self.servers)

    def get(self, server_id: str) -> MCServer | None:
        with self.lock:
            for server in self.servers:
                if server.id == server_id:
                    return server
        return None

    def first(self) -> MCServer | None:
        servers = self.list()
        return servers[0] if servers else None

    def add(self, body: dict) -> tuple[MCServer | None, str]:
        name = " ".join(str(body.get("name") or "").split())[:NAME_MAX]
        if not name:
            return None, "Type a name for the server."
        with self.lock:
            taken = {server.id for server in self.servers}
            base = normalize_id(name)
            server_id = base
            counter = 2
            while server_id in taken:
                server_id = f"{base}-{counter}"[:40]
                counter += 1
            folder = str(body.get("dir") or "").strip() or os.path.join("servers", server_id)
            command = body.get("command")
            if isinstance(command, str):
                command = split_command(command)
            entry = normalize_entry(
                {
                    "id": server_id,
                    "name": name,
                    "dir": folder,
                    "command": command if command else None,
                    "memory_gb": body.get("memory_gb"),
                }
            )
            server = MCServer(self.cfg, entry)
            try:
                os.makedirs(server._server_dir(), exist_ok=True)
            except OSError as err:
                return None, f"Cannot make the server folder: {err}"
            self.servers.append(server)
            self.save()
            return server, f"Server {name} added."

    def remove(self, server_id: str) -> tuple[bool, str]:
        with self.lock:
            server = self.get(server_id)
            if not server:
                return False, "Unknown server."
            with server.lock:
                if server.proc and server.proc.poll() is None:
                    return False, "Stop the server before you remove it."
            self.servers.remove(server)
            self.save()
            return True, f"{server.name} was removed from the panel. Its files stay on the PC."


CFG: dict = {}
MANAGER: Manager | None = None


def safe_file_name(raw: str) -> str:
    """Return a plain file name that ends in .jar or .bat, or ''."""
    name = str(raw or "").strip().strip('"')
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return ""
    if name.startswith(".") or ".." in name:
        return ""
    if any(ch in name for ch in ':*?"<>|') or any(ord(ch) < 32 for ch in name):
        return ""
    if not name.lower().endswith(ALLOWED_FILES):
        return ""
    if len(name) > 120:
        return ""
    return name


class Handler(BaseHTTPRequestHandler):
    server_version = "mc-agent/2.0"

    def log_message(self, fmt: str, *args) -> None:
        sys.stdout.write(f"{time.strftime('%H:%M:%S')} {self.client_address[0]} {fmt % args}\n")
        sys.stdout.flush()

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authed(self) -> bool:
        token = str(CFG.get("token", ""))
        given = self.headers.get("X-Agent-Token", "")
        if not token or not hmac.compare_digest(token, given):
            self._send(401, {"ok": False, "error": "Bad or missing token."})
            return False
        return True

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return {}
        if length <= 0 or length > 65536:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _receive(self, dest: str) -> tuple[bool, str]:
        """Write the request body to dest (in parts). Only for small uploads."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        limit = int(CFG.get("max_upload_mb", 300)) * 1024 * 1024
        if length <= 0:
            self._send(400, {"ok": False, "error": "The file is empty."})
            return False, ""
        if length > limit:
            self.close_connection = True
            self._send(413, {"ok": False, "error": f"The file is larger than {CFG.get('max_upload_mb', 300)} MB."})
            return False, ""
        part = dest + ".part"
        remaining = length
        try:
            with open(part, "wb") as handle:
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    handle.write(chunk)
                    remaining -= len(chunk)
        except OSError as err:
            try:
                os.remove(part)
            except OSError:
                pass
            self._send(500, {"ok": False, "error": f"Cannot save the file: {err}"})
            return False, ""
        if remaining:
            try:
                os.remove(part)
            except OSError:
                pass
            self._send(400, {"ok": False, "error": "The upload stopped early."})
            return False, ""
        return True, part

    def _lines(self, query: str) -> int:
        count = 200
        for part in query.split("&"):
            key, _, value = part.partition("=")
            if key == "lines":
                try:
                    count = max(1, min(500, int(value)))
                except ValueError:
                    pass
        return count

    def _find(self, server_id: str) -> MCServer | None:
        server = MANAGER.get(server_id) if MANAGER else None
        if not server:
            self._send(404, {"ok": False, "error": "Unknown server."})
        return server

    def do_GET(self) -> None:  # noqa: N802
        if not self._authed():
            return
        path, _, query = self.path.partition("?")
        parts = [part for part in path.split("/") if part]
        if parts == ["servers"]:
            self._send(200, {"ok": True, "servers": [server.status() for server in MANAGER.list()]})
            return
        if parts in (["status"], ["logs"]):
            server = MANAGER.first()
            if not server:
                self._send(404, {"ok": False, "error": "No servers yet. Add one first."})
                return
            if parts == ["status"]:
                self._send(200, {"ok": True, **server.status()})
            else:
                self._send(200, {"ok": True, "lines": server.tail(self._lines(query))})
            return
        if len(parts) == 3 and parts[0] == "servers" and parts[2] in ("status", "logs"):
            server = self._find(parts[1])
            if not server:
                return
            if parts[2] == "status":
                self._send(200, {"ok": True, **server.status()})
            else:
                self._send(200, {"ok": True, "lines": server.tail(self._lines(query))})
            return
        self._send(404, {"ok": False, "error": "Unknown path."})

    def do_POST(self) -> None:  # noqa: N802
        if not self._authed():
            return
        path, _, query = self.path.partition("?")
        parts = [part for part in path.split("/") if part]

        if parts == ["servers"]:
            server, message = MANAGER.add(self._body())
            if not server:
                self._send(409, {"ok": False, "error": message})
                return
            self._send(200, {"ok": True, "message": message, "server": server.status()})
            return

        if len(parts) == 3 and parts[0] == "servers" and parts[2] == "file":
            server = self._find(parts[1])
            if not server:
                return
            raw_name = ""
            for query_part in query.split("&"):
                key, _, value = query_part.partition("=")
                if key == "name":
                    raw_name = unquote(value)
            file_name = safe_file_name(raw_name)
            if not file_name:
                self.close_connection = True
                self._send(400, {"ok": False, "error": "Use a file name that ends in .jar or .bat."})
                return
            folder = server._server_dir()
            try:
                os.makedirs(folder, exist_ok=True)
            except OSError as err:
                self._send(500, {"ok": False, "error": f"Cannot make the server folder: {err}"})
                return
            ok, part = self._receive(os.path.join(folder, file_name + ".upload"))
            if not ok:
                return
            done, message = server.save_file(file_name, part, os.replace)
            if not done:
                try:
                    os.remove(part)
                except OSError:
                    pass
                self._send(500, {"ok": False, "error": message})
                return
            if MANAGER:
                MANAGER.save()
            self._send(200, {"ok": True, "message": message, "server": server.status()})
            return

        if len(parts) == 3 and parts[0] == "servers" and parts[2] == "remove":
            server = self._find(parts[1])
            if not server:
                return
            ok, message = MANAGER.remove(parts[1])
            self._send(200 if ok else 409, {"ok": ok, "message": message, "error": "" if ok else message})
            return

        server = None
        action = ""
        if len(parts) == 3 and parts[0] == "servers":
            server = self._find(parts[1])
            if not server:
                return
            action = parts[2]
        elif len(parts) == 1:
            server = MANAGER.first()
            if not server:
                self._send(404, {"ok": False, "error": "No servers yet. Add one first."})
                return
            action = parts[0]

        if action == "start":
            ok, message = server.start()
        elif action == "stop":
            ok, message = server.stop()
        elif action == "restart":
            ok, message = server.restart()
        elif action == "command":
            ok, message = server.command(self._body().get("command", ""))
        else:
            self._send(404, {"ok": False, "error": "Unknown path."})
            return
        self._send(200 if ok else 409, {"ok": ok, "message": message, "error": "" if ok else message, "state": server.state})


def main() -> None:
    global CFG, MANAGER
    CFG = load_config()
    if str(CFG.get("token", "")) in BAD_TOKENS:
        print("Set a long random token in config.json first.")
        print('Make one with:  python -c "import secrets; print(secrets.token_urlsafe(32))"')
        raise SystemExit(1)

    MANAGER = Manager(CFG)
    httpd = ThreadingHTTPServer((str(CFG.get("bind", "0.0.0.0")), int(CFG.get("port", 8765))), Handler)
    print(f"mc-agent ready on http://{CFG['bind']}:{CFG['port']}")
    for server in MANAGER.list():
        print(f"Server {server.name}: {server._server_dir()}")
    if not MANAGER.list():
        print("No servers yet. Add one from the Minecraft panel.")
    print("Keep this window open. Press Ctrl+C to quit.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping agent.")


if __name__ == "__main__":
    main()
