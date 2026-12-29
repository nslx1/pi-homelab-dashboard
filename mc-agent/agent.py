"""Minecraft server agent for the main PC.

The Pi dashboard sends HTTP requests to this small server. It runs one or more
Minecraft servers, sends console commands, stores uploaded start files
(a .jar or .bat), takes world backups, reports live process stats (RAM, CPU)
and keeps the state of each server.

Run on the PC:   python agent.py
Settings file:   config.json (next to this file)
Server list:     servers.json (made and kept by this agent)
Backups:         backups/<server id>/ (zip files, made by this agent)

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
import zipfile
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE, "config.json")
SERVERS_PATH = os.path.join(BASE, "servers.json")
# Time of the last PC start that the agent saw. Used by the "boot only" autostart.
BOOT_PATH = os.path.join(BASE, "last_boot.json")

DEFAULTS = {
    "bind": "0.0.0.0",
    "port": 8765,
    "token": "",
    "server_dir": "server",
    "command": ["java", "-Xmx4G", "-Xms2G", "-jar", "server.jar", "nogui"],
    "stop_timeout": 30,
    "log_lines": 500,
    "max_upload_mb": 300,
    "keep_backups": 5,
    "servers": [],
}

# "Done (3.512s)! For help, type \"help\""
DONE_RE = re.compile(r"Done \([0-9.]+s\)!")
# "[12:00:00] [Server thread/INFO]: Steve joined the game"
JOIN_RE = re.compile(r"(?:^|\]: )([A-Za-z0-9_]{1,16}) joined the game")
LEAVE_RE = re.compile(r"(?:^|\]: )([A-Za-z0-9_]{1,16}) left the game")
# Colour codes that Paper prints, for example "\x1b[38;5;3m"
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

BAD_TOKENS = ("", "change-me", "change-me-to-a-long-random-token")

ALLOWED_FILES = (".jar", ".bat")
NAME_MAX = 40
RESTART_DELAY = 5.0
MAX_CRASHES = 3


def load_config() -> dict:
    config = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as handle:
            config.update(json.load(handle))
    return config


def system_boot_time() -> float | None:
    """Wall-clock time when the PC started, or None if it is not known."""
    try:
        if os.name == "nt":
            import ctypes

            ticks = ctypes.windll.kernel32.GetTickCount64()
            return time.time() - ticks / 1000.0
        with open("/proc/uptime", encoding="utf-8") as handle:
            return time.time() - float(handle.read().split()[0])
    except (OSError, ValueError, AttributeError):
        return None


def read_last_boot() -> float | None:
    try:
        with open(BOOT_PATH, encoding="utf-8") as handle:
            value = json.load(handle).get("boot_time")
        return float(value)
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def write_last_boot(boot_time: float) -> None:
    temp = BOOT_PATH + ".tmp"
    try:
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump({"boot_time": round(boot_time, 1)}, handle)
        os.replace(temp, BOOT_PATH)
    except OSError as err:
        sys.stdout.write(f"Cannot write last_boot.json: {err}\n")


def pc_rebooted_since_last_start() -> bool:
    """True when the PC has restarted since the last time the agent started.

    The agent saves the PC start time at every start. When the agent only
    restarts, the PC start time is the same, so this is False.
    """
    boot = system_boot_time()
    if boot is None:
        return False
    last = read_last_boot()
    write_last_boot(boot)
    return last is not None and boot > last + 60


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


EULA_TEXT = (
    "#By changing the setting below to TRUE you are indicating your agreement to our EULA "
    "(https://aka.ms/MinecraftEULA).\neula=true\n"
)


def write_eula(folder: str) -> None:
    """Write eula.txt (eula=true) into a server folder, if the folder exists."""
    if not os.path.isdir(folder):
        return
    try:
        with open(os.path.join(folder, "eula.txt"), "w", encoding="utf-8") as handle:
            handle.write(EULA_TEXT)
    except OSError:
        pass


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
    entry["autostart"] = bool(entry.get("autostart", False))
    entry["boot_only"] = bool(entry.get("boot_only", False))
    entry["auto_restart"] = bool(entry.get("auto_restart", False))
    entry["eula"] = bool(entry.get("eula", False))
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


# --------------------------------------------------------------------------
# Live process stats (RAM and CPU of the server process and its children)
# --------------------------------------------------------------------------


def _win_process_tree(root_pid: int) -> list[int]:
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    snap = kernel32.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return [root_pid]
    children: dict[int, list[int]] = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            children.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)

    result: list[int] = []
    stack = [root_pid]
    seen: set[int] = set()
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        result.append(pid)
        stack.extend(children.get(pid, []))
    return result


def _win_proc_usage(pid: int) -> tuple[int, float] | None:
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]

    handle = kernel32.OpenProcess(0x0400 | 0x0010, False, pid)
    if not handle:
        return None
    try:
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return None

        def seconds(ft) -> float:
            return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 1e7

        return int(pmc.WorkingSetSize), seconds(times[2]) + seconds(times[3])
    finally:
        kernel32.CloseHandle(handle)


def _linux_proc_usage(pid: int) -> tuple[int, float] | None:
    try:
        with open(f"/proc/{pid}/statm", encoding="utf-8") as handle:
            rss_pages = int(handle.read().split()[1])
        with open(f"/proc/{pid}/stat", encoding="utf-8") as handle:
            rest = handle.read().rsplit(")", 1)[1].split()
        cpu = (int(rest[11]) + int(rest[12])) / os.sysconf("SC_CLK_TCK")
        return rss_pages * os.sysconf("SC_PAGE_SIZE"), cpu
    except (OSError, ValueError, IndexError):
        return None


def process_usage(root_pid: int) -> tuple[int, float, int] | None:
    """Return (ram bytes, cpu seconds, process count) for a process tree."""
    try:
        if os.name == "nt":
            pids = _win_process_tree(root_pid)
            read = _win_proc_usage
        else:
            pids = [root_pid]
            read = _linux_proc_usage
        ram = 0
        cpu = 0.0
        count = 0
        for pid in pids:
            got = read(pid)
            if got:
                ram += got[0]
                cpu += got[1]
                count += 1
        if not count:
            return None
        return ram, cpu, count
    except Exception:  # noqa: BLE001 - stats must never break the status call
        return None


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
        self._stopping = False
        self._crashes = 0
        self.removed = False
        self._cpu_last: tuple[float, float] | None = None
        self._cpu_value: float | None = None
        self.backup_running = False
        self.backup_error: str | None = None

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
        self.logs.append(ANSI_RE.sub("", line))

    def _server_dir(self) -> str:
        folder = str(self.entry.get("dir", "server"))
        if not os.path.isabs(folder):
            folder = os.path.join(BASE, folder)
        return folder

    def _backup_dir(self) -> str:
        return os.path.join(BASE, "backups", self.id)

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

    def _write_property(self, key: str, value: str) -> tuple[bool, str]:
        path = os.path.join(self._server_dir(), "server.properties")
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                lines = handle.read().splitlines()
        except OSError as err:
            return False, f"Cannot read server.properties: {err}"
        found = False
        for index, line in enumerate(lines):
            if "=" in line and line.split("=", 1)[0].strip() == key:
                lines[index] = f"{key}={value}"
                found = True
                break
        if not found:
            lines.append(f"{key}={value}")
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("\n".join(lines) + "\n")
        except OSError as err:
            return False, f"Cannot write server.properties: {err}"
        self._info = None
        self._info_mtime = None
        return True, "Saved."

    # -- queries ----------------------------------------------------------

    def live_stats(self) -> dict | None:
        """RAM (MB) and CPU (%) of the running server process tree."""
        proc = self.proc
        if not proc or proc.poll() is not None:
            self._cpu_last = None
            self._cpu_value = None
            return None
        usage = process_usage(proc.pid)
        if not usage:
            return None
        ram, cpu, count = usage
        now = time.time()
        cpu_pct = self._cpu_value
        if self._cpu_last is None:
            self._cpu_last = (now, cpu)
            cpu_pct = None
        else:
            elapsed = now - self._cpu_last[0]
            if elapsed >= 0.2:
                cores = os.cpu_count() or 1
                used = (cpu - self._cpu_last[1]) / elapsed * 100.0 / cores
                cpu_pct = round(max(0.0, min(100.0, used)), 1)
                self._cpu_last = (now, cpu)
        self._cpu_value = cpu_pct
        return {"ram_mb": round(ram / 1048576, 1), "cpu_pct": cpu_pct, "processes": count}

    def files_list(self) -> list[dict]:
        items: list[dict] = []
        try:
            names = os.listdir(self._server_dir())
        except OSError:
            return items
        for name in names:
            if not name.lower().endswith(ALLOWED_FILES):
                continue
            try:
                size = os.path.getsize(os.path.join(self._server_dir(), name))
            except OSError:
                continue
            items.append({"name": name, "size_mb": round(size / 1048576, 2)})
        items.sort(key=lambda item: item["name"].lower())
        return items

    def backups_list(self) -> list[dict]:
        items: list[dict] = []
        folder = self._backup_dir()
        try:
            names = os.listdir(folder)
        except OSError:
            return items
        for name in names:
            if not name.lower().endswith(".zip"):
                continue
            try:
                stat = os.stat(os.path.join(folder, name))
            except OSError:
                continue
            items.append({"name": name, "size_mb": round(stat.st_size / 1048576, 2), "time": round(stat.st_mtime)})
        items.sort(key=lambda item: item["time"], reverse=True)
        return items[:20]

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
                "custom_command": " ".join(str(part) for part in (self.entry.get("command") or [])),
                "can_start": bool(command),
                "memory_gb": self.entry.get("memory_gb"),
                "autostart": bool(self.entry.get("autostart")),
                "boot_only": bool(self.entry.get("boot_only")),
                "auto_restart": bool(self.entry.get("auto_restart")),
                "eula": bool(self.entry.get("eula")),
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
                "files": self.files_list(),
                "backups": self.backups_list(),
                "backup_running": self.backup_running,
                "backup_error": self.backup_error,
                "stats": self.live_stats(),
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

    def delete_file(self, raw_name: str) -> tuple[bool, str]:
        file_name = safe_file_name(raw_name)
        if not file_name:
            return False, "Use a file name that ends in .jar or .bat."
        with self.lock:
            if str(self.entry.get("file") or "") == file_name:
                return False, "That file is the start file. Pick a different start file first."
            path = os.path.join(self._server_dir(), file_name)
            if not os.path.isfile(path):
                return False, "That file is not in the server folder."
            try:
                os.remove(path)
            except OSError as err:
                return False, f"Cannot delete the file: {err}"
        return True, f"{file_name} was deleted."

    # -- settings ---------------------------------------------------------

    def update_settings(self, body: dict) -> tuple[bool, str]:
        """Change the name, memory, start file, command, port and start rules."""
        with self.lock:
            busy = bool(self.proc and self.proc.poll() is None)
            new_name = None
            new_memory = None
            new_file = None
            new_command = None
            new_port = None
            new_autostart = None
            new_boot_only = None
            new_auto_restart = None
            new_eula = None

            if "name" in body:
                new_name = " ".join(str(body.get("name") or "").split())[:NAME_MAX]
                if not new_name:
                    return False, "Type a name for the server."
            if "memory_gb" in body:
                try:
                    new_memory = float(body.get("memory_gb"))
                except (TypeError, ValueError):
                    return False, "Memory must be a number, for example 2."
                if not 0.5 <= new_memory <= 128:
                    return False, "Memory must be between 0.5 and 128 GB."
            if "file" in body and str(body.get("file") or "").strip():
                new_file = safe_file_name(body.get("file"))
                if not new_file or not os.path.isfile(os.path.join(self._server_dir(), new_file)):
                    return False, "That start file is not in the server folder."
            if "command" in body:
                text = str(body.get("command") or "").strip()
                new_command = split_command(text) if text else []
            if "port" in body and str(body.get("port") or "").strip():
                try:
                    new_port = int(str(body.get("port")).strip())
                except ValueError:
                    return False, "Port must be a number between 1 and 65535."
                if not 1 <= new_port <= 65535:
                    return False, "Port must be a number between 1 and 65535."
                if new_port == self.server_info().get("port"):
                    new_port = None
                elif busy:
                    return False, "Stop the server before you change the port."
                elif not os.path.isfile(os.path.join(self._server_dir(), "server.properties")):
                    return False, "No server.properties yet. Start the server once first."
            if "autostart" in body:
                new_autostart = bool(body.get("autostart"))
            if "boot_only" in body:
                new_boot_only = bool(body.get("boot_only"))
            if "auto_restart" in body:
                new_auto_restart = bool(body.get("auto_restart"))
            if "eula" in body:
                new_eula = bool(body.get("eula"))

            if new_name:
                self.entry["name"] = new_name
            if new_memory is not None:
                self.entry["memory_gb"] = new_memory
            if new_file:
                self.entry["file"] = new_file
                self.entry["command"] = None
            if new_command is not None:
                self.entry["command"] = new_command or None
            if new_autostart is not None:
                self.entry["autostart"] = new_autostart
            if new_boot_only is not None:
                self.entry["boot_only"] = new_boot_only
            if new_auto_restart is not None:
                self.entry["auto_restart"] = new_auto_restart
            if new_eula is not None:
                self.entry["eula"] = new_eula
                if new_eula:
                    write_eula(self._server_dir())
            note = ""
            if new_port is not None:
                done, message = self._write_property("server-port", str(new_port))
                if not done:
                    return False, message
                note = f" Port set to {new_port}. Restart the server to use it."
            return True, f"Saved.{note}"

    # -- backups ----------------------------------------------------------

    def start_backup(self) -> tuple[bool, str]:
        with self.lock:
            if self.backup_running:
                return False, "A backup is already running."
            self.backup_running = True
            self.backup_error = None
        threading.Thread(target=self._backup_worker, daemon=True).start()
        return True, "Backup started. It can take a while for a big world."

    def _backup_worker(self) -> None:
        part = ""
        try:
            proc = self.proc
            if proc and proc.poll() is None:
                try:
                    proc.stdin.write("save-all flush\n")
                    proc.stdin.flush()
                except (OSError, ValueError):
                    pass
                time.sleep(4.0)
            info = self.server_info()
            level = info.get("level_name") or "world"
            folder = self._server_dir()
            names = [level, level + "_nether", level + "_the_end"]
            dirs = [name for name in names if os.path.isdir(os.path.join(folder, name))]
            if not dirs:
                raise RuntimeError(f"No world folder ({level}) in {folder}.")
            backup_dir = self._backup_dir()
            os.makedirs(backup_dir, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            part = os.path.join(backup_dir, f"{level}-{stamp}.zip.part")
            final = os.path.join(backup_dir, f"{level}-{stamp}.zip")
            with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED, allowZip64=True) as archive:
                for name in dirs:
                    base = os.path.join(folder, name)
                    for root, _folders, files in os.walk(base):
                        for file_name in files:
                            full = os.path.join(root, file_name)
                            try:
                                archive.write(full, os.path.relpath(full, folder))
                            except OSError:
                                pass
            os.replace(part, final)
            part = ""
            self._prune_backups(backup_dir)
            self._add_log(f"--- backup saved: {os.path.basename(final)} ---")
        except Exception as err:  # noqa: BLE001 - report any backup failure
            self.backup_error = str(err)
        finally:
            if part:
                try:
                    os.remove(part)
                except OSError:
                    pass
            with self.lock:
                self.backup_running = False

    def _prune_backups(self, backup_dir: str) -> None:
        try:
            keep = max(1, int(self.cfg.get("keep_backups", 5)))
            zips = sorted(name for name in os.listdir(backup_dir) if name.lower().endswith(".zip"))
            for name in zips[:-keep]:
                try:
                    os.remove(os.path.join(backup_dir, name))
                except OSError:
                    pass
        except OSError:
            pass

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
            if self.entry.get("eula"):
                write_eula(folder)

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
            self._stopping = False
            self._cpu_last = None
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
                        self._crashes = 0
                    match = JOIN_RE.search(line)
                    if match and match.group(1) not in self.players:
                        self.players.append(match.group(1))
                    match = LEAVE_RE.search(line)
                    if match and match.group(1) in self.players:
                        self.players.remove(match.group(1))
        except (OSError, ValueError):
            pass

        code = proc.wait()
        restart = False
        with self.lock:
            if self.proc is proc:
                expected = self._stopping
                self._stopping = False
                self.proc = None
                self.players = []
                self._cpu_last = None
                if expected:
                    self._add_log("--- server stopped ---")
                elif self.state == "starting":
                    if any("agree to the eula" in line.lower() for line in self.logs):
                        self.last_error = (
                            "You need to agree to the Minecraft EULA. Tick “Minecraft EULA accepted” "
                            "in Server settings, then press Start."
                        )
                    else:
                        self.last_error = "The server stopped before it was ready. Check the console."
                    self._add_log("--- server stopped before it was ready ---")
                elif code not in (0, None):
                    self.last_error = f"The server exited with code {code}. Check the console."
                self._set_state("offline")
                if not expected and self.entry.get("auto_restart") and not self.removed:
                    self._crashes += 1
                    if self._crashes > MAX_CRASHES:
                        self.last_error = "The server stopped 3 times in a row. Auto restart is off."
                        self._add_log("--- auto restart stopped after 3 tries ---")
                    else:
                        restart = True
                        self._add_log(f"--- auto restart in {int(RESTART_DELAY)} seconds ---")
        if restart:
            timer = threading.Timer(RESTART_DELAY, self._auto_start)
            timer.daemon = True
            timer.start()

    def _auto_start(self) -> None:
        with self.lock:
            if self.removed or self.proc is not None or self.state != "offline":
                return
        self.start()

    def stop(self) -> tuple[bool, str]:
        with self.lock:
            proc = self.proc
            if not proc or proc.poll() is not None:
                return False, "The server is not running."
            self._stopping = True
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
                    "autostart": body.get("autostart", False),
                    "boot_only": body.get("boot_only", False),
                    "auto_restart": body.get("auto_restart", False),
                    "eula": body.get("eula", False),
                }
            )
            server = MCServer(self.cfg, entry)
            try:
                os.makedirs(server._server_dir(), exist_ok=True)
            except OSError as err:
                return None, f"Cannot make the server folder: {err}"
            if entry["eula"]:
                write_eula(server._server_dir())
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
            server.removed = True
            self.servers.remove(server)
            self.save()
            return True, f"{server.name} was removed from the panel. Its files stay on the PC."


CFG: dict = {}
MANAGER: Manager | None = None


class Handler(BaseHTTPRequestHandler):
    server_version = "mc-agent/3.0"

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

        if len(parts) == 3 and parts[0] == "servers" and parts[2] == "settings":
            server = self._find(parts[1])
            if not server:
                return
            ok, message = server.update_settings(self._body())
            if ok and MANAGER:
                MANAGER.save()
            self._send(200 if ok else 409, {"ok": ok, "message": message, "error": "" if ok else message, "server": server.status()})
            return

        if len(parts) == 3 and parts[0] == "servers" and parts[2] == "delete_file":
            server = self._find(parts[1])
            if not server:
                return
            ok, message = server.delete_file(str(self._body().get("name") or ""))
            if ok and MANAGER:
                MANAGER.save()
            self._send(200 if ok else 409, {"ok": ok, "message": message, "error": "" if ok else message, "server": server.status()})
            return

        if len(parts) == 3 and parts[0] == "servers" and parts[2] == "backup":
            server = self._find(parts[1])
            if not server:
                return
            ok, message = server.start_backup()
            self._send(200 if ok else 409, {"ok": ok, "message": message, "error": "" if ok else message, "state": server.state})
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
    # pythonw.exe has no console window, so stdout and stderr are None.
    # Use os.devnull so print and the HTTP log do not fail with an error.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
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
    rebooted = pc_rebooted_since_last_start()
    for server in MANAGER.list():
        if not server.entry.get("autostart"):
            continue
        if server.entry.get("boot_only") and not rebooted:
            print(f"Skip auto start {server.name}: PC restart only, and the PC did not restart.")
            continue
        ok, message = server.start()
        print(f"Auto start {server.name}: {message}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping agent.")


if __name__ == "__main__":
    main()
