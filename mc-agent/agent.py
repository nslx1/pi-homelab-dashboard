"""Minecraft server agent for the main PC.

The Pi dashboard sends HTTP requests to this small server. It starts and stops
the Minecraft server, sends console commands, and reports the state.

Run on the PC:   python agent.py
Settings file:   config.json (next to this file)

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

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE, "config.json")

DEFAULTS = {
    "bind": "0.0.0.0",
    "port": 8765,
    "token": "",
    "server_dir": "server",
    "command": ["java", "-Xmx4G", "-Xms2G", "-jar", "server.jar", "nogui"],
    "stop_timeout": 30,
    "log_lines": 500,
}

# "Done (3.512s)! For help, type \"help\""
DONE_RE = re.compile(r"Done \([0-9.]+s\)!")
# "[12:00:00] [Server thread/INFO]: Steve joined the game"
JOIN_RE = re.compile(r"(?:^|\]: )([A-Za-z0-9_]{1,16}) joined the game")
LEAVE_RE = re.compile(r"(?:^|\]: )([A-Za-z0-9_]{1,16}) left the game")

BAD_TOKENS = ("", "change-me", "change-me-to-a-long-random-token")


def load_config() -> dict:
    config = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as handle:
            config.update(json.load(handle))
    return config


class MCServer:
    """Owns the Minecraft server process and its state."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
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

    def _set_state(self, state: str) -> None:
        self.state = state
        self.state_since = time.time()

    def _add_log(self, line: str) -> None:
        self.logs.append(line)

    def _server_dir(self) -> str:
        folder = str(self.cfg.get("server_dir", "server"))
        if not os.path.isabs(folder):
            folder = os.path.join(BASE, folder)
        return folder

    def _command_list(self) -> list[str]:
        command = self.cfg.get("command", [])
        if isinstance(command, str):
            command = [command]
        return [str(part) for part in command]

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
            return {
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

    # -- actions ----------------------------------------------------------

    def start(self) -> tuple[bool, str]:
        with self.lock:
            if self.proc and self.proc.poll() is None:
                return False, "The server is already running."

            command = self._command_list()
            if not command:
                return False, "The command in config.json is empty."

            folder = self._server_dir()
            if not os.path.isdir(folder):
                return False, f"Server folder not found: {folder}"

            program = command[0]
            if os.path.sep not in program and shutil.which(program) is None:
                return False, f"Cannot find '{program}'. Install Java or edit the command in config.json."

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


CFG: dict = {}
SERVER: MCServer | None = None


class Handler(BaseHTTPRequestHandler):
    server_version = "mc-agent/1.0"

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
        if length <= 0 or length > 4096:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def do_GET(self) -> None:  # noqa: N802
        if not self._authed():
            return
        path, _, query = self.path.partition("?")
        if path == "/status":
            self._send(200, {"ok": True, **SERVER.status()})
            return
        if path == "/logs":
            count = 200
            for part in query.split("&"):
                key, _, value = part.partition("=")
                if key == "lines":
                    try:
                        count = max(1, min(500, int(value)))
                    except ValueError:
                        pass
            self._send(200, {"ok": True, "lines": SERVER.tail(count)})
            return
        self._send(404, {"ok": False, "error": "Unknown path."})

    def do_POST(self) -> None:  # noqa: N802
        if not self._authed():
            return
        path = self.path.partition("?")[0]
        if path == "/start":
            ok, message = SERVER.start()
        elif path == "/stop":
            ok, message = SERVER.stop()
        elif path == "/restart":
            ok, message = SERVER.restart()
        elif path == "/command":
            ok, message = SERVER.command(self._body().get("command", ""))
        else:
            self._send(404, {"ok": False, "error": "Unknown path."})
            return
        self._send(200 if ok else 409, {"ok": ok, "message": message, "state": SERVER.state})


def main() -> None:
    global CFG, SERVER
    CFG = load_config()
    if str(CFG.get("token", "")) in BAD_TOKENS:
        print("Set a long random token in config.json first.")
        print('Make one with:  python -c "import secrets; print(secrets.token_urlsafe(32))"')
        raise SystemExit(1)

    SERVER = MCServer(CFG)
    httpd = ThreadingHTTPServer((str(CFG.get("bind", "0.0.0.0")), int(CFG.get("port", 8765))), Handler)
    print(f"mc-agent ready on http://{CFG['bind']}:{CFG['port']}")
    print(f"Server folder: {SERVER._server_dir()}")
    print("Keep this window open. Press Ctrl+C to quit.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping agent.")


if __name__ == "__main__":
    main()
