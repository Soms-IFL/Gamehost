"""IFL Gamehost - a desktop manager for hosting IFL Gamecast servers.

Runs any number of Gamecast servers (https://github.com/Soms-IFL/Gamecast)
side by side from one copy of Gamecast. Each server gets its own port, bind
address, admin password and data folder, and its console output is shown in
the window and saved to logs/.

Styled after the Gamecast website: its navy dark theme (and light theme),
Inter and Barlow Condensed type, and the IFL crest, all from assets/.

Needs only Python 3 (with Tkinter) and Node.js 18 or newer.
"""

import base64
import collections
import ctypes
import glob
import json
import os
import queue
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
import zipfile
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, filedialog

APP_NAME = "IFL Gamehost"
APP_VERSION = "1.3.1"
APP_REPO = "Soms-IFL/Gamehost"
UPDATE_API = f"https://api.github.com/repos/{APP_REPO}/releases/latest"
# Updates are only downloaded from GitHub (release files redirect to its download hosts).
UPDATE_HOSTS = {"github.com", "api.github.com", "codeload.github.com", "objects.githubusercontent.com",
                "release-assets.githubusercontent.com"}
UPDATE_EVERY = 12 * 3600
APP_DIR = os.path.dirname(os.path.abspath(__file__))
ASSET_DIR = os.path.join(APP_DIR, "assets")
CONFIG_FILE = os.path.join(APP_DIR, "gamehost.json")
SHIM_FILE = os.path.join(APP_DIR, "gamehost_shim.js")
LOG_DIR = os.path.join(APP_DIR, "logs")
REPO_URL = "https://github.com/Soms-IFL/Gamecast"

# Where Gamecast can be downloaded from. Both sites host the same repositories.
SOURCES = {
    "github": {"label": "GitHub", "base": "https://github.com/Soms-IFL"},
    "ezject": {"label": "EZject", "base": "https://ezject.colebolebole.site/IFL"},
}

# Gamecast versions Gamehost can install. Each has its own shared copy (settings key) and repo.
VERSIONS = {
    "2.0": {"label": "Gamecast 2.0", "about": "Season 5, two conferences, 3D Gamecast (latest)",
            "repo": "Gamecast", "setting": "gamecast_dir", "folder": "Gamecast",
            "size": "about 50 MB"},
    "v1": {"label": "Gamecast v1", "about": "the original twelve-club league (archived, no longer updated)",
           "repo": "v1", "setting": "gamecast_v1_dir", "folder": "Gamecast-v1",
           "size": "a few MB"},
}


def repo_url(version, source):
    """The web address of a Gamecast version's repository on a download source."""
    return f"{SOURCES.get(source, SOURCES['github'])['base']}/{VERSIONS[version]['repo']}"


IS_WIN = os.name == "nt"
NO_WINDOW = 0x08000000 if IS_WIN else 0           # CREATE_NO_WINDOW
NEW_GROUP = 0x00000200 if IS_WIN else 0           # CREATE_NEW_PROCESS_GROUP
LOG_LINES = 5000
ANY_HOSTS = ("", "0.0.0.0", "::")

DEFAULT_SETTINGS = {
    "gamecast_dir": os.path.join(APP_DIR, "Gamecast"),
    "gamecast_v1_dir": os.path.join(APP_DIR, "Gamecast-v1"),
    "source": "github",            # where Gamecast is downloaded from (a SOURCES key)
    "node": "node",
    "stop_timeout": 15,
    "theme": "dark",
    "check_updates": True,
    "skip_version": "",
    "last_update_check": 0,
    "close_to_tray": True,         # Windows: the window's X hides Gamehost to the tray
    "tray_hint_shown": False,
}

SERVER_DEFAULTS = {
    "name": "League",
    "port": 3000,
    "host": "0.0.0.0",
    "password": "",
    "data_dir": "",
    "version": "2.0",          # which shared Gamecast copy to run, when gamecast_dir is empty
    "gamecast_dir": "",        # a specific Gamecast folder instead (imported installs, custom copies)
    "api_rate": 120,
    "video_max_mb": 3072,
    "extra_args": "",
    "auto_restart": True,
    "autostart": False,
}

# ---------------------------------------------------------------- theme
# Colours are the Gamecast site's CSS variables (gamecast.css :root and dark).

THEMES = {
    "dark": {
        "bg": "#080f1c", "surface": "#111d30", "surface-2": "#16243a", "surface-3": "#20324d",
        "text": "#f2f6ff", "text-2": "#dce7fa", "muted": "#a3b4cd", "border": "#243551", "border-2": "#364d6b",
        "nav": "#091426", "nav-ink": "#ffffff", "nav-muted": "#b7c4da", "nav-line": "#25354f",
        "accent": "#69adff", "tab-line": "#72b5ff", "link": "#8abeff", "wordmark": "#89bfff",
        "live": "#ff2a2a", "good": "#3fbf62", "bad": "#ff6b6b", "warn": "#f08c3a", "gold": "#c99a2e",
        "chip": "#233650", "console": "#060c17", "console-ink": "#dce7fa",
        "solid": "#f2f6ff", "solid-ink": "#0b1a33",
    },
    "light": {
        "bg": "#edf1f7", "surface": "#ffffff", "surface-2": "#f5f8fc", "surface-3": "#e3eaf3",
        "text": "#12213a", "text-2": "#263854", "muted": "#52647d", "border": "#d9e1eb", "border-2": "#c0ccdf",
        "nav": "#091426", "nav-ink": "#ffffff", "nav-muted": "#b7c4da", "nav-line": "#25354f",
        "accent": "#1761ce", "tab-line": "#72b5ff", "link": "#1254b6", "wordmark": "#89bfff",
        "live": "#dd0000", "good": "#16803c", "bad": "#c81e1e", "warn": "#b54708", "gold": "#c99a2e",
        "chip": "#ececef", "console": "#0c1628", "console-ink": "#dce7fa",
        "solid": "#12213a", "solid-ink": "#ffffff",
    },
}
# the "Watch The Split" button
PRIMARY_GRADIENT = ("#114caa", "#122649", "#9c301e")
PRIMARY_STROKE = "#5997eb"


def blend(a, b, t):
    a, b = a.lstrip("#"), b.lstrip("#")
    ca = [int(a[i:i + 2], 16) for i in (0, 2, 4)]
    cb = [int(b[i:i + 2], 16) for i in (0, 2, 4)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def load_private_fonts():
    """Make the bundled Inter / Barlow Condensed fonts usable without installing them."""
    if not IS_WIN:
        return
    for f in glob.glob(os.path.join(ASSET_DIR, "fonts", "*.ttf")):
        try:
            ctypes.windll.gdi32.AddFontResourceExW(f, 0x10, 0)   # FR_PRIVATE
        except (AttributeError, OSError):
            pass


def dark_titlebar(win, dark):
    if not IS_WIN:
        return
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        val = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):   # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), 4) == 0:
                break
        cap = ctypes.c_int(0x00261409 if dark else 0x00ffffff)   # caption colour, BGR (#091426 navy)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap), 4)
    except (AttributeError, OSError):
        pass


# ---------------------------------------------------------------- helpers

def slugify(text):
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return s or "server"


def lan_ips():
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass
    try:  # the address used for the default route
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(ips)


def hosts_overlap(a, b):
    return a in ANY_HOSTS or b in ANY_HOSTS or a == b


def port_in_use(port, host="0.0.0.0"):
    """True if something on this PC is already listening on the port."""
    for probe in ("127.0.0.1",) + (() if host in ANY_HOSTS or host.startswith("127.") else (host,)):
        try:
            with socket.create_connection((probe, port), timeout=0.3):
                return True
        except OSError:
            pass
    fam = socket.AF_INET6 if ":" in host else socket.AF_INET
    bind_host = "0.0.0.0" if host == "" else host
    try:
        with socket.socket(fam, socket.SOCK_STREAM) as s:
            if IS_WIN:
                s.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", -5), 1)
            else:
                # Node listens with SO_REUSEADDR, so a port whose last server just stopped (its old
                # connections still in TIME_WAIT) is free to it. Without this the test bind fails
                # for a minute or more after every stop on Linux and macOS.
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((bind_host, port))
    except OSError:
        return True
    return False


_FIREWALL = []


def linux_firewall():
    """'ufw' or 'firewalld' if one is running on this Linux PC (they block other devices by default)."""
    if IS_WIN or sys.platform == "darwin":
        return None
    if not _FIREWALL:
        name = None
        for unit in ("ufw", "firewalld"):
            try:
                r = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True, timeout=3)
                if r.stdout.strip() == "active":
                    name = unit
                    break
            except (OSError, subprocess.SubprocessError):
                break
        _FIREWALL.append(name)
    return _FIREWALL[0]


def firewall_hint(port):
    fw = linux_firewall()
    if fw == "ufw":
        return f"ufw is on, so other devices can't reach this server until you allow it:  sudo ufw allow {port}/tcp"
    if fw == "firewalld":
        return ("firewalld is on, so other devices can't reach this server until you allow it:  "
                f"sudo firewall-cmd --permanent --add-port={port}/tcp && sudo firewall-cmd --reload")
    return None


def fmt_uptime(seconds):
    seconds = int(seconds)
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    if d:
        return f"{d}d {h}h {m}m"
    if h:
        return f"{h}h {m}m"
    return f"{m}m {s:02d}s"


def open_path(path):
    if IS_WIN:
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def run_elevated_powershell(script):
    """Run a PowerShell script with a UAC prompt (Windows only)."""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    rc = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", "powershell.exe",
        f"-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -EncodedCommand {encoded}", None, 0)
    return rc > 32


# ---------------------------------------------------------------- config

def load_config():
    cfg = {"settings": dict(DEFAULT_SETTINGS), "servers": []}
    error = None
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                raw = json.load(f)
            cfg["settings"].update(raw.get("settings", {}))
            for s in raw.get("servers", []):
                srv = dict(SERVER_DEFAULTS)
                srv.update(s)
                cfg["servers"].append(srv)
        except (OSError, ValueError) as e:
            error = f"Could not read gamehost.json, so Gamehost started with no servers.\n\n{e}"
    return cfg, error


def save_config(cfg):
    tmp = CONFIG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, CONFIG_FILE)


# ---------------------------------------------------------------- finding existing Gamecast servers

SCAN_SKIP = {"node_modules", "appdata", "library", "$recycle.bin", "windows", "program files",
             "program files (x86)", "programdata", "proc", "sys", "dev", "snap", "public", "videos",
             "thumbs", "site-packages", "dist-packages", "__pycache__"}


def read_json(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def is_gamecast_install(d):
    """A folder holding Gamecast's server.js (v1 or 2.0)."""
    if not os.path.isfile(os.path.join(d, "server.js")):
        return False
    pkg = read_json(os.path.join(d, "package.json")) or {}
    return pkg.get("name") == "ifl-simulator" or "International Football League" in str(pkg.get("description", ""))


def gamecast_label(install):
    """'2.0' for the Season 5 code, 'v1' for the original release."""
    if not install:
        return ""
    if os.path.isfile(os.path.join(install, "postseason.js")) or os.path.isfile(os.path.join(install, "public", "arena.js")):
        return "2.0"
    return "v1"


def is_league_data(d):
    """A Gamecast data folder: has a saved league, or a config.json with an admin password."""
    if os.path.isfile(os.path.join(d, "league.json")):
        return True
    cfg = read_json(os.path.join(d, "config.json"))
    return isinstance(cfg, dict) and "adminPassword" in cfg


def systemd_services(unit_dir="/etc/systemd/system"):
    """Gamecast systemd units on Linux: {install dir: {"unit", "data_dir", "port", "host"}}."""
    found = {}
    for unit in glob.glob(os.path.join(unit_dir, "*.service")):
        try:
            with open(unit, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            continue
        if "server.js" not in text:
            continue
        info = {"unit": os.path.basename(unit)[:-len(".service")]}
        wd = None
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("WorkingDirectory="):
                wd = line.split("=", 1)[1].strip().strip('"')
            elif line.startswith("Environment="):
                for part in shlex.split(line.split("=", 1)[1]):
                    k, _, v = part.partition("=")
                    if k == "IFL_DATA_DIR":
                        info["data_dir"] = v
                    elif k == "PORT" and v.isdigit():
                        info["port"] = int(v)
                    elif k == "HOST":
                        info["host"] = v
        if wd:
            if "data_dir" in info and not os.path.isabs(info["data_dir"]):
                info["data_dir"] = os.path.join(wd, info["data_dir"])
            found[os.path.normcase(os.path.abspath(wd))] = info
    return found


def startup_shortcuts(install):
    """Windows Startup-folder shortcuts (made by Gamecast's setup.bat) that start this install."""
    if not IS_WIN or not install:
        return []
    folder = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup")
    needles = [install.lower().encode(enc, "ignore") for enc in ("utf-16-le", "mbcs")]
    hits = []
    for lnk in glob.glob(os.path.join(folder, "*.lnk")):
        try:
            with open(lnk, "rb") as f:
                data = f.read().lower()
        except OSError:
            continue
        if any(n and n in data for n in needles):
            hits.append(lnk)
    return hits


def default_scan_roots():
    home = os.path.expanduser("~")
    roots = [home, os.path.dirname(APP_DIR)]
    if not IS_WIN:
        roots += ["/opt", "/srv", "/var/www"]
    seen, out = set(), []
    for r in roots:
        k = os.path.normcase(os.path.abspath(r))
        if os.path.isdir(r) and k not in seen:
            seen.add(k)
            out.append(r)
    return out


def scan_for_gamecast(roots, max_depth=4, limit=40000, cancel=None):
    """Find Gamecast installs and stand-alone data folders under the given folders.

    Returns a list of dicts: name, install (or None), data_dir, port, host, version,
    has_league, saved (mtime of league.json), service (Linux unit name), shortcuts."""
    services = systemd_services() if not IS_WIN else {}
    own = os.path.normcase(os.path.abspath(os.path.join(APP_DIR, "Gamecast")))
    installs, datas = [], []
    visited = 0
    stack = [(os.path.abspath(r), 0) for r in roots]
    seen = set()
    while stack:
        d, depth = stack.pop()
        key = os.path.normcase(d)
        if key in seen:
            continue
        seen.add(key)
        visited += 1
        if visited > limit or (cancel and cancel()):
            break
        if is_gamecast_install(d):
            installs.append(d)
            continue                    # its data folder is handled with it
        if is_league_data(d):
            datas.append(d)
            continue
        if depth >= max_depth:
            continue
        try:
            with os.scandir(d) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False) and not e.name.startswith(".") \
                            and e.name.lower() not in SCAN_SKIP:
                        stack.append((e.path, depth + 1))
        except OSError:
            pass

    found, used = [], set()
    for inst in installs:
        svc = services.get(os.path.normcase(inst), {})
        data_dir = os.path.abspath(svc.get("data_dir") or os.path.join(inst, "data"))
        if os.path.normcase(inst) == own and not is_league_data(data_dir):
            continue                    # Gamehost's own, unused copy of Gamecast
        used.add(os.path.normcase(data_dir))
        found.append(describe_league(data_dir, inst, svc))
    for d in datas:
        if os.path.normcase(d) not in used:
            used.add(os.path.normcase(d))
            found.append(describe_league(d, None, {}))
    found.sort(key=lambda f: (f["name"].lower(), f["data_dir"].lower()))
    return found


def describe_league(data_dir, install, svc):
    cfg = read_json(os.path.join(data_dir, "config.json")) or {}
    league = os.path.join(data_dir, "league.json")
    port = svc.get("port") or cfg.get("port") or 3000
    try:
        port = int(port)
    except (TypeError, ValueError):
        port = 3000
    base = install or (os.path.dirname(data_dir) if os.path.basename(data_dir).lower() == "data" else data_dir)
    return {
        "name": os.path.basename(base.rstrip("\\/")) or "League",
        "install": install,
        "data_dir": data_dir,
        "port": port,
        "host": svc.get("host") or cfg.get("host") or "0.0.0.0",
        "version": gamecast_label(install),
        "has_league": os.path.isfile(league),
        "saved": os.path.getmtime(league) if os.path.isfile(league) else None,
        "service": svc.get("unit"),
        "shortcuts": startup_shortcuts(install),
    }


def folder_size(path):
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
    return total


# ---------------------------------------------------------------- Gamehost updates

def parse_version(text):
    """'v1.2.0' -> (1, 2, 0); None if it isn't a version."""
    m = re.match(r"\s*v?(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return tuple(int(x or 0) for x in m.groups()) if m else None


def _check_host(url):
    host = urllib.parse.urlsplit(url).hostname or ""
    if host not in UPDATE_HOSTS:
        raise ValueError(f"refusing to download from {host or url}")


def http_open(url, timeout=20, accept=None):
    _check_host(url)
    req = urllib.request.Request(url, headers={"User-Agent": f"IFL-Gamehost/{APP_VERSION}",
                                               "Accept": accept or "*/*"})
    resp = urllib.request.urlopen(req, timeout=timeout)
    _check_host(resp.geturl())          # after any redirects
    return resp


def fetch_latest_release():
    """The newest published Gamehost release on GitHub."""
    with http_open(UPDATE_API, timeout=10, accept="application/vnd.github+json") as r:
        data = json.load(r)
    asset = next((a for a in data.get("assets", []) if a.get("name", "").lower().endswith(".zip")), None)
    return {
        "tag": data.get("tag_name", ""),
        "version": parse_version(data.get("tag_name", "")),
        "name": data.get("name") or data.get("tag_name", ""),
        "url": data.get("html_url", f"https://github.com/{APP_REPO}/releases"),
        "notes": data.get("body") or "",
        "published": (data.get("published_at") or "")[:10],
        "asset_url": asset["browser_download_url"] if asset else data.get("zipball_url"),
        "asset_name": asset["name"] if asset else "source.zip",
        "digest": (asset or {}).get("digest") or "",
    }


def version_str(v):
    return ".".join(str(x) for x in v) if v else "?"


def install_update(info, app_dir, out):
    """Download the release zip, check it, back up the files it replaces, and unpack it over app_dir.

    Only files that are in the release are written; gamehost.json, servers/, logs/ and the
    Gamecast copies are never in a release, so they are left alone."""
    import hashlib
    with tempfile.TemporaryDirectory() as tmp:
        zpath = os.path.join(tmp, "update.zip")
        out(f"Downloading {info['asset_name']}…")
        h = hashlib.sha256()
        with http_open(info["asset_url"], timeout=60) as r, open(zpath, "wb") as f:
            while True:
                chunk = r.read(65536)
                if not chunk:
                    break
                h.update(chunk)
                f.write(chunk)
        algo, _, want = info.get("digest", "").partition(":")
        if algo == "sha256":
            if h.hexdigest() != want.lower():
                raise ValueError("the download doesn't match the checksum GitHub published for it")
            out("Checksum matches the one GitHub published.")
        with zipfile.ZipFile(zpath) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
            app_file = next((n for n in names if n.endswith("gamehost.pyw") and n.count("/") <= 1), None)
            if not app_file:
                raise ValueError("this download doesn't contain Gamehost")
            prefix = app_file[:-len("gamehost.pyw")]
            files = []
            for info_z in z.infolist():
                n = info_z.filename
                if n.endswith("/") or not n.startswith(prefix):
                    continue
                rel = n[len(prefix):]
                parts = rel.split("/")
                if not rel or ".." in parts or os.path.isabs(rel) or ":" in rel:
                    raise ValueError(f"unsafe path in the download: {n}")
                files.append((info_z, rel))
            backup = os.path.join(app_dir, "backups", f"gamehost-{APP_VERSION}")
            out(f"Backing up the current files to {backup}")
            for _zi, rel in files:
                cur = os.path.join(app_dir, *rel.split("/"))
                if os.path.isfile(cur):
                    dst = os.path.join(backup, *rel.split("/"))
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(cur, dst)
            changed = pending = 0
            for zi, rel in files:
                dst = os.path.join(app_dir, *rel.split("/"))
                data = z.read(zi)
                try:
                    with open(dst, "rb") as f:
                        if f.read() == data:
                            continue            # unchanged
                except OSError:
                    pass
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                tmp_dst = dst + ".new"
                with open(tmp_dst, "wb") as f:
                    f.write(data)
                mode = (zi.external_attr >> 16) & 0o777
                if mode and not IS_WIN:
                    os.chmod(tmp_dst, mode)
                try:
                    os.replace(tmp_dst, dst)
                    changed += 1
                except PermissionError:
                    pending += 1                # in use (a loaded font); swapped in at the next start
            out(f"Updated {changed} file{'s' if changed != 1 else ''}"
                + (f"; {pending} more will be swapped in when Gamehost restarts." if pending else "."))
    return True


def apply_pending_updates(app_dir):
    """Finish an update: move files that were in use (left as *.new) into place. Runs before fonts load."""
    for dirpath, dirs, files in os.walk(app_dir):
        dirs[:] = [d for d in dirs if d not in ("Gamecast", "Gamecast-v1", "servers", "logs", "backups", ".git",
                                                 "node_modules")]
        for f in files:
            if f.endswith(".new"):
                p = os.path.join(dirpath, f)
                try:
                    os.replace(p, p[:-4])
                except OSError:
                    pass


def resume_file():
    return os.path.join(APP_DIR, ".resume.json")


# ---------------------------------------------------------------- server process

class Instance:
    """One configured Gamecast server and its running process, if any."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.proc = None
        self.state = "stopped"      # stopped starting running stopping crashed restarting
        self.started_at = None
        self.lines = collections.deque(maxlen=LOG_LINES)
        self.logf = None
        self.want_running = False
        self.restart_after_stop = False
        self.stop_deadline = None
        self.restart_times = collections.deque()
        self.restart_job = None
        self.exit_code = None
        self.run_dir = None         # the Gamecast folder the running process was started from

    @property
    def id(self):
        return self.cfg["id"]

    @property
    def alive(self):
        return self.proc is not None and self.proc.poll() is None


STATE_LABEL = {"stopped": "Offline", "starting": "Starting", "running": "Live", "stopping": "Stopping",
               "crashed": "Crashed", "restarting": "Restarting"}
STATE_COLOR = {"stopped": "muted", "starting": "warn", "running": "good", "stopping": "warn",
               "crashed": "bad", "restarting": "warn"}


# ---------------------------------------------------------------- themed widgets

class Look:
    """Theme palette, fonts and cached SVG artwork shared by every widget."""

    def __init__(self, root, theme):
        self.root = root
        self.scale = root.winfo_fpixels("1i") / 96.0
        self.images = {}
        fams = set(tkfont.families(root))

        def pick(*names):
            return next((n for n in names if n in fams), None)
        # Windows lists the 800-weight files as their own families ("Inter ExtraBold");
        # fontconfig on Linux usually lists them under the base family, reached with weight=bold.
        ui = pick("Inter", "Segoe UI", "Cantarell", "Noto Sans", "DejaVu Sans") or "TkDefaultFont"
        ui_b = pick("Inter ExtraBold") or ui
        disp = pick("Barlow Condensed ExtraBold", "Barlow Condensed", "Bahnschrift Condensed",
                    "Arial Narrow", "Liberation Sans Narrow", "DejaVu Sans Condensed") or ui
        bold = "normal" if ui_b != ui else "bold"
        dbold = "normal" if disp == "Barlow Condensed ExtraBold" else "bold"
        self.f = {
            "ui": tkfont.Font(root, family=ui, size=10),
            "ui-b": tkfont.Font(root, family=ui_b, size=10, weight=bold),
            "sm": tkfont.Font(root, family=ui, size=9),
            "sm-b": tkfont.Font(root, family=ui_b, size=8, weight=bold),
            "xs-b": tkfont.Font(root, family=ui_b, size=7, weight=bold),
            "tile": tkfont.Font(root, family=ui_b, size=10, weight=bold),
            "wm": tkfont.Font(root, family=disp, size=19, weight=dbold, slant="italic"),
            "h1": tkfont.Font(root, family=disp, size=23, weight=dbold),
            "h2": tkfont.Font(root, family=disp, size=16, weight=dbold),
            "h3": tkfont.Font(root, family=disp, size=14, weight=dbold),
            "mono": tkfont.Font(root, family=pick("Cascadia Mono", "Consolas", "DejaVu Sans Mono",
                                                              "Liberation Mono") or "TkFixedFont", size=9),
        }
        self.svg_ok = True
        try:
            tk.PhotoImage(master=root, data='<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2"/>',
                          format="svg")
        except tk.TclError:
            self.svg_ok = False
        self.set_theme(theme)

    def set_theme(self, theme):
        self.name = theme if theme in THEMES else "dark"
        self.P = THEMES[self.name]
        self.images.clear()

    def px(self, n):
        return int(round(n * self.scale))

    def svg(self, key, svg_text):
        img = self.images.get(key)
        if img is None and self.svg_ok:
            img = self.images[key] = tk.PhotoImage(master=self.root, data=svg_text, format="svg")
        return img

    def rrect(self, w, h, r, fill, stroke=None, gradient=None):
        """Antialiased rounded rectangle as a PhotoImage (None if SVG is unavailable)."""
        key = ("rr", w, h, r, fill, stroke, gradient)
        sw = max(1, self.px(1)) if stroke else 0
        defs = ""
        if gradient:
            stops = "".join(f'<stop offset="{o}" stop-color="{c}"/>' for o, c in zip((0, 0.65, 1), gradient))
            defs = (f'<defs><linearGradient id="g" gradientUnits="userSpaceOnUse" x1="0" y1="0" '
                    f'x2="{w}" y2="{h * 0.4:.1f}">{stops}</linearGradient></defs>')
            fill = "url(#g)"
        s = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}">{defs}'
             f'<rect x="{sw / 2}" y="{sw / 2}" width="{w - sw}" height="{h - sw}" rx="{r}" ry="{r}" '
             f'fill="{fill or "none"}" stroke="{stroke or "none"}" stroke-width="{sw}"/></svg>')
        return self.svg(key, s)

    def crest(self, height):
        key = ("crest", height)
        if key not in self.images and self.svg_ok:
            path = os.path.join(ASSET_DIR, "IFL.svg")
            try:
                self.images[key] = tk.PhotoImage(master=self.root, file=path,
                                                 format=f"svg -scaletoheight {height}")
            except tk.TclError:
                self.images[key] = None
        return self.images.get(key)


class Pill(tk.Canvas):
    """Rounded button in the style of the Gamecast site.

    kind: primary (blue-to-red gradient, like "Watch The Split"), solid (white,
    like "Meet the Trojans"), ghost (card-coloured outline), danger, chip
    (non-clickable status pill), icon (square nav button)."""

    def __init__(self, parent, look, text="", command=None, kind="ghost", small=False, dot=None,
                 upper=False, bg=None, width=None):
        self.look = look
        self.kind = kind
        self.command = command
        self.small = small
        self.dot = dot
        self.upper = upper
        self.enabled = True
        self.hover = False
        self.text = text
        self.fixed_width = width
        self.pbg = bg or parent.cget("bg")
        super().__init__(parent, bg=self.pbg, highlightthickness=0, bd=0,
                         cursor="hand2" if command else "")
        if command:
            self.bind("<Enter>", lambda e: self._hover(True))
            self.bind("<Leave>", lambda e: self._hover(False))
            self.bind("<ButtonRelease-1>", self._click)
        self.render()

    def _hover(self, on):
        self.hover = on
        self.render()

    def _click(self, e):
        if self.enabled and self.command and 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height():
            self.command()

    def set(self, text=None, enabled=None, dot=None):
        changed = False
        if text is not None and text != self.text:
            self.text, changed = text, True
        if enabled is not None and enabled != self.enabled:
            self.enabled, changed = enabled, True
            self.config(cursor="hand2" if enabled and self.command else "")
        if dot is not None and dot != self.dot:
            self.dot, changed = dot, True
        if changed:
            self.render()

    def render(self):
        L, P = self.look, self.look.P
        self.delete("all")
        chip = self.kind == "chip"
        font = L.f["sm-b"] if chip or self.small else L.f["ui-b"]
        text = self.text.upper() if self.upper or chip else self.text
        h = L.px(30 if self.small else (32 if chip else 34))
        padx = L.px(12 if self.small or chip else 15)
        dotw = L.px(14) if self.dot else 0
        if self.kind == "icon":
            w = h
        else:
            w = self.fixed_width or (font.measure(text) + dotw + 2 * padx)
        r = L.px(7) if self.kind == "icon" else h // 2
        grad = None
        fg = P["text-2"]
        on = self.enabled
        if self.kind == "primary":
            fill, stroke, grad, fg = None, (P["tab-line"] if self.hover else PRIMARY_STROKE), PRIMARY_GRADIENT, "#ffffff"
        elif self.kind == "solid":
            fill, stroke, fg = (blend(P["solid"], P["accent"], 0.15) if self.hover else P["solid"]), None, P["solid-ink"]
        elif self.kind == "icon":
            fill = blend(P["nav"], "#ffffff", 0.08 if self.hover else 0.0)
            stroke, fg = blend(P["nav"], "#ffffff", 0.18), "#ffffff"
        elif chip:
            fill, stroke, fg = P["surface"], P["border"], P["text-2"]
        else:
            fill = P["surface-2"] if self.hover else P["surface"]
            stroke = P["border-2"] if self.hover else P["border"]
            fg = P["bad"] if self.kind == "danger" else P["text-2"]
        if not on:
            grad, fill, stroke, fg = None, P["surface"], P["border"], P["border-2"]
        self.config(width=w, height=h)
        img = L.rrect(w, h, r, fill, stroke, grad)
        if img:
            self.create_image(0, 0, image=img, anchor="nw")
        else:
            self.create_rectangle(0, 0, w - 1, h - 1, fill=fill or grad[0], outline=stroke or fill or grad[0])
        x = (w - font.measure(text) - dotw) / 2
        if self.dot:
            self.create_text(x, h / 2, text="●", anchor="w", fill=P.get(self.dot, self.dot) if on else fg,
                             font=L.f["sm-b"])
        self.create_text(x + dotw, h / 2, text=text, anchor="w", fill=fg, font=font)


class Check(tk.Frame):
    """Checkbox: rounded box that fills with the accent colour and a tick."""

    def __init__(self, parent, look, text, variable, command=None):
        self.look, self.var, self.command = look, variable, command
        bg = parent.cget("bg")
        super().__init__(parent, bg=bg, cursor="hand2")
        s = look.px(16)
        self.box = tk.Canvas(self, width=s, height=s, bg=bg, highlightthickness=0, bd=0)
        self.box.pack(side="left")
        self.lbl = tk.Label(self, text=text, font=look.f["ui"], fg=look.P["text-2"], bg=bg)
        self.lbl.pack(side="left", padx=(look.px(8), 0))
        for w in (self, self.box, self.lbl):
            w.bind("<Button-1>", self._toggle)
        self.var.trace_add("write", lambda *a: self.render())
        self.render()

    def _toggle(self, _e=None):
        self.var.set(not self.var.get())
        if self.command:
            self.command()

    def render(self):
        L, P = self.look, self.look.P
        s = L.px(16)
        on = bool(self.var.get())
        self.box.delete("all")
        img = L.rrect(s, s, L.px(4), P["accent"] if on else (P["bg"] if L.name == "dark" else P["surface-2"]),
                      None if on else P["border-2"])
        if img:
            self.box.create_image(0, 0, image=img, anchor="nw")
        else:
            self.box.create_rectangle(0, 0, s - 1, s - 1, fill=P["accent"] if on else P["surface"],
                                      outline=P["border-2"])
        if on:
            w = max(2, L.px(2))
            self.box.create_line(s * .25, s * .52, s * .43, s * .7, s * .76, s * .32,
                                 fill="#ffffff", width=w, capstyle="round", joinstyle="round")


class Card(tk.Frame):
    """Rounded panel (12px corners, 1px border) like the site's cards."""

    def __init__(self, parent, look, outer_bg=None):
        self.look = look
        P = look.P
        self.outer = outer_bg or P["bg"]
        super().__init__(parent, bg=self.outer)
        self._img_label = tk.Label(self, bd=0, bg=self.outer)
        self._img_label.place(x=0, y=0, relwidth=1, relheight=1)
        inset = look.px(4) if look.svg_ok else 1
        if not look.svg_ok:
            self.config(bg=P["border"])
        self.body = tk.Frame(self, bg=P["surface"])
        self.body.pack(fill="both", expand=True, padx=inset, pady=inset)
        self._size = None
        self._job = None
        self.bind("<Configure>", self._on_configure)

    def _on_configure(self, e):
        if (e.width, e.height) == self._size or not self.look.svg_ok:
            return
        self._size = (e.width, e.height)
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(30, self._draw)

    def _draw(self):
        self._job = None
        if not self._size or self._size[0] < 4 or self._size[1] < 4:
            return
        w, h = self._size
        P = self.look.P
        s = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}">'
             f'<rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="{self.look.px(12)}" '
             f'fill="{P["surface"]}" stroke="{P["border"]}"/></svg>')
        self._img = tk.PhotoImage(master=self, data=s, format="svg")
        self._img_label.config(image=self._img)


def section_title(parent, look, text, bg=None, big=True):
    """Section heading with the site's 3px accent bar."""
    P = look.P
    bg = bg or parent.cget("bg")
    f = tk.Frame(parent, bg=bg)
    tk.Frame(f, bg=P["accent"], width=look.px(3), height=look.px(13)).pack(side="left", padx=(0, look.px(9)))
    lbl = tk.Label(f, text=text.upper(), font=look.f["h2" if big else "h3"], fg=P["text"], bg=bg)
    lbl.pack(side="left")
    f.label = lbl
    return f


# ---------------------------------------------------------------- dialogs

class Dialog(tk.Toplevel):
    """Base for themed modal windows."""

    def __init__(self, app, title, heading=None, parent=None):
        super().__init__(parent or app.root)
        self.app = app
        self.look = app.look
        P = self.look.P
        self.title(title)
        self.transient(parent or app.root)
        self.resizable(False, False)
        self.configure(bg=P["surface"])
        self.withdraw()
        px = self.look.px
        head = tk.Frame(self, bg=P["nav"])
        head.pack(fill="x")
        tk.Frame(self, bg=P["nav-line"], height=1).pack(fill="x")
        crest = self.look.crest(px(30))
        if crest:
            tk.Label(head, image=crest, bg=P["nav"]).pack(side="left", padx=(px(14), px(8)), pady=px(8))
        tk.Label(head, text=(heading or title).upper(), font=self.look.f["h3"], fg=P["nav-ink"],
                 bg=P["nav"]).pack(side="left", pady=px(10), padx=(0 if crest else px(14), 0))
        self.body = tk.Frame(self, bg=P["surface"], padx=px(18), pady=px(14))
        self.body.pack(fill="both", expand=True)
        self.buttons = tk.Frame(self, bg=P["surface"], padx=px(18), pady=px(14))
        self.buttons.pack(fill="x")
        self.bind("<Escape>", lambda e: self.destroy())

    def add_button(self, text, command, kind="ghost"):
        b = Pill(self.buttons, self.look, text, command, kind=kind)
        b.pack(side="right", padx=(self.look.px(8), 0))
        return b

    def show(self):
        self.update_idletasks()
        dark_titlebar(self, self.look.name == "dark")
        self.app.center(self)
        self.deiconify()
        self.grab_set()
        self.focus_set()
        self.wait_window()

    # small form helpers
    def label(self, parent, text, row, col=0):
        tk.Label(parent, text=text.upper(), font=self.look.f["sm-b"], fg=self.look.P["muted"],
                 bg=parent.cget("bg")).grid(row=row, column=col, sticky="w", pady=self.look.px(5),
                                            padx=(0, self.look.px(14)))

    def hint(self, parent, text, row, col=1, span=2):
        tk.Label(parent, text=text, font=self.look.f["sm"], fg=self.look.P["muted"], bg=parent.cget("bg"),
                 justify="left").grid(row=row, column=col, columnspan=span, sticky="w",
                                      pady=(0, self.look.px(4)))


class MessageDialog(Dialog):
    def __init__(self, app, title, message, buttons, parent=None, tone=None):
        super().__init__(app, APP_NAME, heading=title, parent=parent)
        P = self.look.P
        self.result = None
        if tone:
            tk.Frame(self.body, bg=P[tone], width=self.look.px(3)).pack(side="left", fill="y",
                                                                         padx=(0, self.look.px(12)))
        tk.Label(self.body, text=message, font=self.look.f["ui"], fg=P["text-2"], bg=P["surface"],
                 justify="left", wraplength=self.look.px(440)).pack(anchor="w")
        for i, (text, value, kind) in enumerate(reversed(buttons)):
            self.add_button(text, lambda v=value: self._done(v), kind)
        self.bind("<Return>", lambda e: self._done(buttons[0][1]))
        self.show()

    def _done(self, v):
        self.result = v
        self.destroy()


class ServerDialog(Dialog):
    def __init__(self, app, srv, title):
        super().__init__(app, title)
        P, px = self.look.P, self.look.px
        self.result = None
        self.orig_id = srv.get("id")
        self.v = {
            "name": tk.StringVar(value=srv["name"]),
            "port": tk.StringVar(value=str(srv["port"])),
            "host": tk.StringVar(value=srv["host"]),
            "password": tk.StringVar(value=srv["password"]),
            "data_dir": tk.StringVar(value=srv["data_dir"]),
            "gamecast_dir": tk.StringVar(value=srv["gamecast_dir"]),
            "api_rate": tk.StringVar(value=str(srv["api_rate"])),
            "video_max_mb": tk.StringVar(value=str(srv["video_max_mb"])),
            "extra_args": tk.StringVar(value=srv["extra_args"]),
            "auto_restart": tk.BooleanVar(value=srv["auto_restart"]),
            "autostart": tk.BooleanVar(value=srv["autostart"]),
        }
        self.show_pw = tk.BooleanVar(value=False)
        self.data_dir_auto = not srv["data_dir"] or srv["data_dir"] == app.default_data_dir(srv["name"])

        f = self.body
        f.columnconfigure(1, weight=1)
        bg = P["surface"]
        r = 0

        def row_frame(row):
            fr = tk.Frame(f, bg=bg)
            fr.grid(row=row, column=1, columnspan=2, sticky="ew")
            return fr

        self.label(f, "Name", r)
        name_e = ttk.Entry(f, textvariable=self.v["name"], width=46)
        name_e.grid(row=r, column=1, columnspan=2, sticky="ew")
        self.v["name"].trace_add("write", self._name_changed)
        r += 1

        # Gamecast version: a shared copy (2.0 or v1) or a specific folder
        self.choices = [(k, f"{v['label']}  —  {v['about']}") for k, v in VERSIONS.items()]
        self.choices.append(("custom", "A specific Gamecast folder"))
        self.orig_version = app.server_version(srv)[0] if srv.get("id") else None
        start = "custom" if srv["gamecast_dir"] else srv.get("version", "2.0")
        self.choice = tk.StringVar(value=dict(self.choices)[start])
        self.label(f, "Gamecast", r)
        ttk.Combobox(f, textvariable=self.choice, state="readonly", width=60,
                     values=[t for _, t in self.choices]).grid(row=r, column=1, columnspan=2, sticky="ew")
        self.choice.trace_add("write", lambda *a: self._version_changed())
        r += 1
        self.gc_row = row_frame(r)
        self.gc_entry = ttk.Entry(self.gc_row, textvariable=self.v["gamecast_dir"])
        self.gc_entry.pack(side="left", fill="x", expand=True)
        self.gc_browse = Pill(self.gc_row, self.look, "Browse…", lambda: self._browse("gamecast_dir"), small=True)
        self.gc_browse.pack(side="left", padx=(px(8), 0))
        self.gc_row_index = r
        r += 1
        self.version_note = tk.Label(f, text="", font=self.look.f["sm"], fg=P["muted"], bg=bg, justify="left")
        self.version_note.grid(row=r, column=1, columnspan=2, sticky="w", pady=(0, px(4)))
        self.v["gamecast_dir"].trace_add("write", lambda *a: self._version_changed())
        r += 1

        self.label(f, "Port", r)
        pf = row_frame(r)
        ttk.Spinbox(pf, from_=1, to=65535, textvariable=self.v["port"], width=8).pack(side="left")
        Pill(pf, self.look, "Find a free port", self._free_port, small=True).pack(side="left", padx=px(8))
        self.port_note = tk.Label(pf, text="", font=self.look.f["sm-b"], fg=P["bad"], bg=bg)
        self.port_note.pack(side="left")
        self.v["port"].trace_add("write", lambda *a: self._check_port())
        r += 1

        self.label(f, "Listen on", r)
        ttk.Combobox(f, textvariable=self.v["host"], width=18,
                     values=["0.0.0.0", "127.0.0.1", "::"]).grid(row=r, column=1, sticky="w")
        self.v["host"].trace_add("write", lambda *a: self._check_port())
        r += 1
        self.hint(f, "0.0.0.0 lets other devices connect · 127.0.0.1 is this PC only", r)
        r += 1

        self.label(f, "Admin password", r)
        pwf = row_frame(r)
        self.pw_entry = ttk.Entry(pwf, textvariable=self.v["password"], show="•", width=24)
        self.pw_entry.pack(side="left", fill="x", expand=True)
        Check(pwf, self.look, "Show", self.show_pw,
                        command=lambda: self.pw_entry.config(show="" if self.show_pw.get() else "•")
                        ).pack(side="left", padx=px(8))
        Pill(pwf, self.look, "Generate", self._gen_pw, small=True).pack(side="left")
        r += 1
        self.hint(f, "Leave empty to keep the one in the data folder (Gamecast makes one if there is none)", r)
        r += 1

        self.label(f, "Data folder", r)
        df = row_frame(r)
        ttk.Entry(df, textvariable=self.v["data_dir"]).pack(side="left", fill="x", expand=True)
        Pill(df, self.look, "Browse…", lambda: self._browse("data_dir"), small=True).pack(side="left", padx=(px(8), 0))
        r += 1
        self.hint(f, "Holds the league, settings and videos. Pick an existing data folder to host that league.", r)
        r += 1


        self.label(f, "API rate limit", r)
        af = row_frame(r)
        ttk.Spinbox(af, from_=0, to=100000, textvariable=self.v["api_rate"], width=8).pack(side="left")
        tk.Label(af, text="requests a minute per IP (0 = no limit)", font=self.look.f["sm"], fg=P["muted"],
                 bg=bg).pack(side="left", padx=px(8))
        r += 1

        self.label(f, "Video storage", r)
        vf = row_frame(r)
        ttk.Spinbox(vf, from_=0, to=1000000, textvariable=self.v["video_max_mb"], width=8).pack(side="left")
        tk.Label(vf, text="MB at most for saved replay videos", font=self.look.f["sm"], fg=P["muted"],
                 bg=bg).pack(side="left", padx=px(8))
        r += 1

        self.label(f, "Extra arguments", r)
        ttk.Entry(f, textvariable=self.v["extra_args"]).grid(row=r, column=1, columnspan=2, sticky="ew")
        r += 1
        self.hint(f, "Passed to server.js, for example --preview", r)
        r += 1

        Check(f, self.look, "Restart automatically if it crashes", self.v["auto_restart"]).grid(row=r, column=1, columnspan=2, sticky="w",
                                                              pady=(px(8), px(2)))
        r += 1
        Check(f, self.look, "Start this server when Gamehost opens", self.v["autostart"]).grid(row=r, column=1, columnspan=2, sticky="w")

        self.add_button("Save server", self._ok, kind="primary")
        self.add_button("Cancel", self.destroy)
        self.bind("<Return>", lambda e: self._ok())
        self._check_port()
        self._version_changed()
        name_e.focus_set()
        self.after(50, name_e.focus_set)
        self.show()

    def _err(self, msg):
        self.app.alert("Check the server", msg, parent=self, tone="bad")

    def _selected_version(self):
        text = self.choice.get()
        return next((k for k, t in self.choices if t == text), "2.0")

    def _version_changed(self):
        P = self.look.P
        key = self._selected_version()
        if key == "custom":
            self.gc_row.grid()
            d = self.v["gamecast_dir"].get().strip()
            if not d:
                note, color = "Choose the folder that holds Gamecast's server.js.", P["muted"]
            elif self.app.gamecast_ok(d):
                ver = gamecast_label(d)
                note, color = f"Found {VERSIONS[ver]['label']} in this folder.", P["good"]
            else:
                note, color = "No Gamecast server.js in this folder.", P["bad"]
        else:
            self.gc_row.grid_remove()
            shared = self.app.shared_dir(key)
            if self.app.gamecast_ok(shared):
                note, color = f"Installed in {shared}", P["muted"]
            else:
                note, color = (f"Not installed yet. Gamehost downloads it ({VERSIONS[key]['size']}) from "
                               f"{self.app.repo_url(key)} when you save."), P["warn"]
        self.version_note.config(text=note, fg=color)

    def _name_changed(self, *a):
        if self.data_dir_auto:
            self.v["data_dir"].set(self.app.default_data_dir(self.v["name"].get()))

    def _browse(self, key):
        d = filedialog.askdirectory(parent=self, initialdir=self.v[key].get() or APP_DIR)
        if d:
            self.v[key].set(os.path.normpath(d))
            if key == "data_dir":
                self.data_dir_auto = False

    def _gen_pw(self):
        self.v["password"].set(secrets.token_urlsafe(12))
        self.show_pw.set(True)
        self.pw_entry.config(show="")

    def _free_port(self):
        host = self.v["host"].get().strip()
        try:
            start = int(self.v["port"].get())
        except ValueError:
            start = 3000
        p = self.app.find_free_port(start, host, exclude=self.orig_id)
        if p:
            self.v["port"].set(str(p))

    def _check_port(self):
        try:
            port = int(self.v["port"].get())
        except ValueError:
            self.port_note.config(text="")
            return
        other = self.app.port_conflict(port, self.v["host"].get().strip(), exclude=self.orig_id)
        self.port_note.config(text=f"USED BY {other['name'].upper()}" if other else "")

    def _ok(self):
        name = self.v["name"].get().strip()
        if not name:
            return self._err("Give the server a name.")
        if any(s["name"].lower() == name.lower() and s["id"] != self.orig_id for s in self.app.cfg["servers"]):
            return self._err(f"There is already a server called “{name}”.")
        try:
            port = int(self.v["port"].get())
            assert 1 <= port <= 65535
        except (ValueError, AssertionError):
            return self._err("The port must be a number from 1 to 65535.")
        try:
            api_rate = int(self.v["api_rate"].get())
            video = int(self.v["video_max_mb"].get())
            assert api_rate >= 0 and video >= 0
        except (ValueError, AssertionError):
            return self._err("API rate limit and video storage must be whole numbers.")
        host = self.v["host"].get().strip() or "0.0.0.0"
        other = self.app.port_conflict(port, host, exclude=self.orig_id)
        if other:
            return self._err(f"Port {port} is already used by “{other['name']}”. Pick another port.")
        data_dir = self.v["data_dir"].get().strip() or self.app.default_data_dir(name)
        for s in self.app.cfg["servers"]:
            if s["id"] != self.orig_id and os.path.normcase(os.path.abspath(s["data_dir"])) == \
                    os.path.normcase(os.path.abspath(data_dir)):
                return self._err(f"“{s['name']}” already uses that data folder. Two servers sharing one "
                                 "league would overwrite each other's saves.")
        key = self._selected_version()
        gdir = self.v["gamecast_dir"].get().strip() if key == "custom" else ""
        if key == "custom":
            if not self.app.gamecast_ok(gdir):
                return self._err("Choose a folder that holds Gamecast's server.js, or pick 2.0 or v1.")
            new_ver = gamecast_label(gdir)
        else:
            new_ver = key
        has_league = os.path.isfile(os.path.join(data_dir, "league.json"))
        if self.orig_version and has_league and new_ver != self.orig_version:
            if self.orig_version == "v1" and new_ver == "2.0":
                ok = self.app.confirm(
                    "Upgrade this league to 2.0?",
                    "This league was played on Gamecast v1. Gamecast 2.0 upgrades the save when it starts "
                    "(Season 5 and the conference split), and v1 can't read it after that.\n\n"
                    "Back up the data folder first. Gamecast's UPDATE.txt also suggests checking a copy with  "
                    "node server.js --check-upgrade.", yes="Switch to 2.0", no="Go back", parent=self, tone="warn")
            else:
                ok = self.app.confirm(
                    f"Switch to {VERSIONS.get(new_ver, {}).get('label', new_ver)}?",
                    f"This league was played on {VERSIONS.get(self.orig_version, {}).get('label', 'another version')}. "
                    "Older Gamecast versions can't read newer saves, and replays only match the rules they "
                    "were played under. Only do this with a backup of the data folder.",
                    yes="Switch anyway", no="Go back", parent=self, tone="bad")
            if not ok:
                return
        self.result = {
            "name": name, "port": port, "host": host,
            "password": self.v["password"].get(),
            "data_dir": os.path.normpath(data_dir),
            "version": new_ver if new_ver in VERSIONS else "2.0",
            "gamecast_dir": gdir,
            "api_rate": api_rate, "video_max_mb": video,
            "extra_args": self.v["extra_args"].get().strip(),
            "auto_restart": self.v["auto_restart"].get(),
            "autostart": self.v["autostart"].get(),
        }
        self.destroy()


class SettingsDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "Settings")
        P, px = self.look.P, self.look.px
        st = app.cfg["settings"]
        self.dirs = {k: tk.StringVar(value=app.shared_dir(k)) for k in VERSIONS}
        self.source = tk.StringVar(value=SOURCES[app.source()]["label"])
        self.node = tk.StringVar(value=st["node"])
        self.timeout = tk.StringVar(value=str(st["stop_timeout"]))
        self.login = tk.BooleanVar(value=os.path.exists(app.startup_file()) if IS_WIN else False)
        f = self.body
        f.columnconfigure(1, weight=1)
        bg = P["surface"]
        r = 0

        tk.Label(f, text="Gamehost keeps one shared copy of each Gamecast version. Servers pick a version "
                         "in Add / Edit.", font=self.look.f["sm"], fg=P["muted"], bg=bg
                 ).grid(row=r, column=0, columnspan=2, sticky="w", pady=(0, px(6)))
        r += 1
        for k, v in VERSIONS.items():
            self.label(f, v["label"], r)
            gf = tk.Frame(f, bg=bg)
            gf.grid(row=r, column=1, sticky="ew")
            ttk.Entry(gf, textvariable=self.dirs[k], width=50).pack(side="left", fill="x", expand=True)
            Pill(gf, self.look, "Browse…", lambda var=self.dirs[k]: self._browse(var), small=True
                 ).pack(side="left", padx=(px(8), 0))
            installed = app.gamecast_ok(app.shared_dir(k))
            Pill(gf, self.look, "Update" if installed else "Install", lambda k=k: self._install(k),
                 kind="ghost" if installed else "primary", small=True).pack(side="left", padx=(px(6), 0))
            r += 1
            users = [i.cfg["name"] for i in app.instances.values()
                     if not i.cfg.get("gamecast_dir") and i.cfg.get("version", "2.0") == k]
            state = "Installed" if installed else "Not installed"
            used = f" · used by {', '.join(users)}" if users else " · no servers use it"
            self.hint(f, f"{state}{used}", r, col=1, span=1)
            r += 1

        self.label(f, "Download from", r)
        ttk.Combobox(f, textvariable=self.source, state="readonly", width=18,
                     values=[s["label"] for s in SOURCES.values()]).grid(row=r, column=1, sticky="w")
        r += 1
        src_hint = tk.Label(f, font=self.look.f["sm"], fg=P["muted"], bg=bg, justify="left")
        src_hint.grid(row=r, column=1, sticky="w", pady=(0, px(4)))

        def show_source(*a):
            base = SOURCES[self._selected_source()]["base"].split("://")[1]
            src_hint.config(text=f"Gamecast installs and updates come from {base}")
        self.source.trace_add("write", show_source)
        show_source()
        r += 1

        self.label(f, "Node.js", r)
        nf = tk.Frame(f, bg=bg)
        nf.grid(row=r, column=1, sticky="ew")
        ttk.Entry(nf, textvariable=self.node).pack(side="left", fill="x", expand=True)
        Pill(nf, self.look, "Browse…", self._browse_node, small=True).pack(side="left", padx=(px(8), 0))
        r += 1
        self.label(f, "Stop timeout", r)
        tf = tk.Frame(f, bg=bg)
        tf.grid(row=r, column=1, sticky="w")
        ttk.Spinbox(tf, from_=2, to=300, textvariable=self.timeout, width=6).pack(side="left")
        tk.Label(tf, text="seconds to let a server save before it is force-closed", font=self.look.f["sm"],
                 fg=P["muted"], bg=bg).pack(side="left", padx=px(8))
        r += 1
        self.label(f, "Updates", r)
        uf = tk.Frame(f, bg=bg)
        uf.grid(row=r, column=1, sticky="ew")
        self.check_updates = tk.BooleanVar(value=st.get("check_updates", True))
        Check(uf, self.look, "Check for new Gamehost releases", self.check_updates).pack(side="left")
        Pill(uf, self.look, "Check now", self._check_now, small=True).pack(side="right")
        r += 1
        last = st.get("last_update_check") or 0
        when = time.strftime("%d %b %Y %H:%M", time.localtime(last)) if last else "never"
        self.hint(f, f"You have Gamehost {APP_VERSION} · last checked {when} · github.com/{APP_REPO}/releases",
                  r, col=1, span=1)
        r += 1
        self.close_to_tray = tk.BooleanVar(value=st.get("close_to_tray", True))
        if IS_WIN:
            self.label(f, "Background", r)
            Check(f, self.look, "Closing the window keeps Gamehost and its servers running in the system tray",
                  self.close_to_tray).grid(row=r, column=1, sticky="w")
            r += 1
            Check(f, self.look, "Open Gamehost when I sign in to Windows "
                                    "(in the tray; starts the servers marked to start)",
                  self.login).grid(row=r, column=1, sticky="w", pady=(px(6), 0))
        self.add_button("Save", self._ok, kind="primary")
        self.add_button("Cancel", self.destroy)
        self.show()

    def _browse(self, var):
        d = filedialog.askdirectory(parent=self, initialdir=var.get() or APP_DIR)
        if d:
            var.set(os.path.normpath(d))

    def _selected_source(self):
        return next((k for k, s in SOURCES.items() if s["label"] == self.source.get()), "github")

    def _install(self, k):
        if self._ok():
            self.app.update_gamecast([k])

    def _check_now(self):
        if self._ok():
            self.app.check_updates(manual=True)

    def _browse_node(self):
        p = filedialog.askopenfilename(parent=self, filetypes=[("node", "node.exe node"), ("All files", "*")])
        if p:
            self.node.set(os.path.normpath(p))

    def _ok(self):
        try:
            timeout = max(2, int(self.timeout.get()))
        except ValueError:
            self.app.alert("Settings", "Stop timeout must be a number.", parent=self, tone="bad")
            return False
        st = self.app.cfg["settings"]
        for k, v in VERSIONS.items():
            st[v["setting"]] = os.path.normpath(self.dirs[k].get().strip() or DEFAULT_SETTINGS[v["setting"]])
        st["source"] = self._selected_source()
        st["node"] = self.node.get().strip() or "node"
        st["stop_timeout"] = timeout
        st["check_updates"] = bool(self.check_updates.get())
        st["close_to_tray"] = bool(self.close_to_tray.get())
        if IS_WIN:
            self.app.set_login_start(self.login.get())
        self.app.save()
        self.destroy()
        self.app.refresh_header()
        self.app.refresh_all()
        return True


class TaskWindow(Dialog):
    """Shows output from a background job such as downloading Gamecast."""

    def __init__(self, app, title):
        super().__init__(app, title)
        P = self.look.P
        self.resizable(True, True)
        self.text = tk.Text(self.body, wrap="word", font=self.look.f["mono"], state="disabled", width=80,
                            height=16, bg=P["console"], fg=P["console-ink"], relief="flat", bd=0,
                            padx=self.look.px(10), pady=self.look.px(8))
        self.text.pack(fill="both", expand=True)
        self.btn = self.add_button("Working…", self.destroy, kind="ghost")
        self.btn.set(enabled=False)
        self.update_idletasks()
        dark_titlebar(self, self.look.name == "dark")
        app.center(self)
        self.deiconify()

    def write(self, line):
        self.text.config(state="normal")
        self.text.insert("end", line.rstrip("\n") + "\n")
        self.text.see("end")
        self.text.config(state="disabled")

    def finish(self, ok):
        self.write("\nDone." if ok else "\nFailed.")
        self.btn.set(text="Close", enabled=True)


class ImportDialog(Dialog):
    """Finds Gamecast servers already on this computer and picks which to bring into Gamehost."""

    def __init__(self, app, found=None):
        super().__init__(app, "Import existing servers")
        P, px, f = self.look.P, self.look.px, self.look.f
        self.result = None
        self.found = []
        self.picked = set()
        self.roots = default_scan_roots()
        self.cancelled = False
        self.resizable(True, True)
        bg = P["surface"]
        b = self.body

        tk.Label(b, text="Gamehost looks for Gamecast installs and data folders on this computer. Each league "
                         "keeps its port, admin password and saved games.",
                 font=f["ui"], fg=P["text-2"], bg=bg, justify="left", wraplength=px(720)).pack(anchor="w")

        row = tk.Frame(b, bg=bg)
        row.pack(fill="x", pady=(px(12), px(8)))
        tk.Label(row, text="LOOKING IN", font=f["sm-b"], fg=P["muted"], bg=bg).pack(side="left")
        self.where = tk.Label(row, text="", font=f["sm"], fg=P["text-2"], bg=bg, anchor="w")
        self.where.pack(side="left", fill="x", expand=True, padx=px(10))
        self.rescan_btn = Pill(row, self.look, "Scan again", self.scan, small=True)
        self.rescan_btn.pack(side="right")
        Pill(row, self.look, "Choose folder…", self.choose, small=True).pack(side="right", padx=px(6))

        lf = tk.Frame(b, bg=bg, highlightthickness=1, highlightbackground=P["border"])
        lf.pack(fill="both", expand=True)
        cols = ("pick", "version", "port", "status", "location")
        self.tree = ttk.Treeview(lf, columns=cols, selectmode="none", height=8)
        self.tree.heading("#0", text="LEAGUE", anchor="w")
        self.tree.column("#0", width=px(170), stretch=False)
        for c, t, w, s in (("pick", "IMPORT", 64, False), ("version", "GAMECAST", 84, False),
                           ("port", "PORT", 60, False), ("status", "STATUS", 150, False),
                           ("location", "DATA FOLDER", 330, True)):
            self.tree.heading(c, text=t, anchor="w")
            self.tree.column(c, width=px(w), stretch=s, anchor="w")
        self.tree.tag_configure("off", foreground=P["muted"])
        self.tree.tag_configure("warn", foreground=P["warn"])
        self.tree.tag_configure("odd", background=blend(P["surface"], P["surface-2"], 0.6))
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Button-1>", self._click)
        self.note = tk.Label(b, text="", font=f["sm"], fg=P["muted"], bg=bg, anchor="w", justify="left",
                             wraplength=px(720))
        self.note.pack(fill="x", pady=(px(6), px(10)))

        self.own_code = tk.BooleanVar(value=True)
        self.copy_data = tk.BooleanVar(value=False)
        self.drop_shortcuts = tk.BooleanVar(value=True)
        Check(b, self.look, "Run each league from its own Gamecast folder. Turn off to use Gamehost's shared "
                            "copies instead (v1 leagues stay on v1, 2.0 on 2.0)", self.own_code).pack(anchor="w")
        Check(b, self.look, "Copy each league into Gamehost's servers folder and leave the original untouched",
              self.copy_data).pack(anchor="w", pady=(px(6), 0))
        if IS_WIN:
            Check(b, self.look, "Remove Gamecast's own start-at-login shortcuts for these leagues, so they "
                                "don't also start outside Gamehost", self.drop_shortcuts).pack(anchor="w",
                                                                                                 pady=(px(6), 0))

        self.import_btn = self.add_button("Import", self._ok, kind="primary")
        self.add_button("Cancel", self._cancel)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        if found is not None:
            self._show(found)
        else:
            self.after(50, self.scan)
        self.show()

    # scanning runs in a thread so the window stays responsive
    def scan(self):
        P = self.look.P
        self.where.config(text="   ·   ".join(self.roots))
        self.note.config(text="Scanning…", fg=P["muted"])
        self.rescan_btn.set(enabled=False)
        self.import_btn.set(enabled=False)
        for i in self.tree.get_children():
            self.tree.delete(i)
        roots = list(self.roots)

        def job():
            res = scan_for_gamecast(roots, cancel=lambda: self.cancelled)
            for r in res:
                r["running"] = port_in_use(r["port"], r["host"])
            if not self.cancelled:
                self.app.call_soon(self._show, res)
        threading.Thread(target=job, daemon=True).start()

    def choose(self):
        d = filedialog.askdirectory(parent=self, title="Folder with your Gamecast server",
                                    initialdir=os.path.expanduser("~"))
        if d:
            self.roots = [os.path.normpath(d)]
            self.scan()

    def _managed_by(self, item):
        key = os.path.normcase(os.path.abspath(item["data_dir"]))
        for s in self.app.cfg["servers"]:
            if os.path.normcase(os.path.abspath(s["data_dir"])) == key:
                return s["name"]
        return None

    def _show(self, found):
        if not self.winfo_exists():
            return
        P = self.look.P
        self.where.config(text="   ·   ".join(self.roots))
        self.rescan_btn.set(enabled=True)
        self.found = found
        self.picked = set()
        for i in self.tree.get_children():
            self.tree.delete(i)
        notes = []
        for n, item in enumerate(found):
            item.setdefault("running", False)
            managed = self._managed_by(item)
            item["managed"] = managed
            if managed:
                status, tag = f"In Gamehost as {managed}", "off"
            elif item["running"]:
                status, tag = f"Port {item['port']} in use", "warn"
            elif not item["has_league"]:
                status, tag = "No league saved yet", ""
            else:
                saved = time.strftime("%d %b %Y", time.localtime(item["saved"]))
                status, tag = f"Saved {saved}", ""
            iid = str(n)
            if not managed:
                self.picked.add(iid)
            self.tree.insert("", "end", iid=iid, text="  " + item["name"],
                             values=("✓" if iid in self.picked else "—", item["version"] or "—",
                                     item["port"], status, item["data_dir"]),
                             tags=tuple(t for t in (tag, "odd" if n % 2 else "") if t))
        if any(i["running"] and not i["managed"] for i in found):
            notes.append("“Port in use” usually means that league is still running outside Gamehost. Stop it "
                         "(close its start-ifl window, or stop its service) before starting it from Gamehost.")
        if any(i.get("service") and not i["managed"] for i in found):
            units = sorted({i["service"] for i in found if i.get("service") and not i["managed"]})
            notes.append("Gamecast's background service also runs a league here. After importing, turn it off "
                         "with:  sudo systemctl disable --now " + " ".join(units))
        if not found:
            notes.append("No Gamecast servers found here. Use “Choose folder…” to point at the folder that "
                         "holds server.js, or at a data folder.")
        else:
            notes.insert(0, "Click a row to include or skip it.")
        self.note.config(text="\n".join(notes), fg=P["muted"])
        self._update_btn()

    def _click(self, e):
        iid = self.tree.identify_row(e.y)
        if not iid or self.found[int(iid)].get("managed"):
            return
        if iid in self.picked:
            self.picked.discard(iid)
        else:
            self.picked.add(iid)
        self.tree.set(iid, "pick", "✓" if iid in self.picked else "—")
        self._update_btn()

    def _update_btn(self):
        n = len(self.picked)
        self.import_btn.set(text=f"Import {n} server{'s' if n != 1 else ''}" if n else "Import", enabled=n > 0)

    def _cancel(self):
        self.cancelled = True
        self.destroy()

    def _ok(self):
        items = [self.found[int(i)] for i in sorted(self.picked, key=int)]
        if not items:
            return
        own = self.own_code.get()
        self.result = {"items": items, "own_code": own, "copy": self.copy_data.get(),
                       "drop_shortcuts": IS_WIN and self.drop_shortcuts.get()}
        self.cancelled = True
        self.destroy()


# ---------------------------------------------------------------- system tray (Windows)

TRAY_CLASS = "IFLGamehostTray"


class TrayIcon:
    """A Windows notification-area icon with a menu, run on its own thread with a Win32 message loop.

    The app hands it a menu/tooltip snapshot with set_state(); clicks come back to the Tk thread
    through app.call_soon."""

    WM_TRAY = 0x8000 + 1          # WM_APP + 1: icon callback
    WM_REFRESH = 0x8000 + 2       # tooltip changed
    WM_BALLOON = 0x8000 + 3       # show a notification
    WM_SHOWAPP = 0x8000 + 4       # sent by a second copy of Gamehost: bring this one to the front

    def __init__(self, app, icon_path):
        import ctypes.wintypes as wt
        self.app = app
        self.icon_path = icon_path
        self.lock = threading.Lock()
        self.tip = APP_NAME
        self.menu_items = []      # [(label, action or None, flags)]; action None = separator
        self.balloon = None
        self.hwnd = None
        self.ready = threading.Event()
        self.wt = wt
        u32, s32, k32 = ctypes.windll.user32, ctypes.windll.shell32, ctypes.windll.kernel32
        self.u32, self.s32, self.k32 = u32, s32, k32
        LRESULT = ctypes.c_ssize_t
        self.WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        u32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u32.DefWindowProcW.restype = LRESULT
        u32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
        u32.CreateWindowExW.restype = wt.HWND
        u32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
        u32.LoadImageW.restype = wt.HANDLE
        u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND,
                                       wt.LPVOID]
        u32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
        u32.CreatePopupMenu.restype = wt.HMENU
        u32.SetMenuDefaultItem.argtypes = [wt.HMENU, wt.UINT, wt.UINT]
        u32.DestroyMenu.argtypes = [wt.HMENU]
        u32.SetForegroundWindow.argtypes = [wt.HWND]
        u32.DestroyWindow.argtypes = [wt.HWND]
        u32.DestroyIcon.argtypes = [wt.HICON]
        k32.GetModuleHandleW.restype = wt.HMODULE

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT),
                        ("uCallbackMessage", wt.UINT), ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128),
                        ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD), ("szInfo", wt.WCHAR * 256),
                        ("uVersion", wt.UINT), ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                        ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wt.HICON)]
        self.NID = NOTIFYICONDATAW
        s32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.ready.wait(5)

    # --- called from the Tk thread
    def set_state(self, tip, menu_items):
        with self.lock:
            changed = tip != self.tip
            self.tip, self.menu_items = tip[:127], menu_items
        if changed and self.hwnd:
            self.u32.PostMessageW(self.hwnd, self.WM_REFRESH, 0, 0)

    def notify(self, title, text):
        with self.lock:
            self.balloon = (title[:63], text[:255])
        if self.hwnd:
            self.u32.PostMessageW(self.hwnd, self.WM_BALLOON, 0, 0)

    def stop(self):
        if self.hwnd:
            self.u32.PostMessageW(self.hwnd, 0x0010, 0, 0)     # WM_CLOSE
            self.thread.join(3)
            self.hwnd = None

    # --- tray thread
    def _nid(self, flags):
        nid = self.NID()
        nid.cbSize = ctypes.sizeof(self.NID)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = flags
        nid.uCallbackMessage = self.WM_TRAY
        nid.hIcon = self.hicon
        with self.lock:
            nid.szTip = self.tip
        return nid

    def _add(self):
        self.s32.Shell_NotifyIconW(0, ctypes.byref(self._nid(0x01 | 0x02 | 0x04)))   # NIM_ADD: message|icon|tip

    def _run(self):
        u32, wt = self.u32, self.wt
        hinst = self.k32.GetModuleHandleW(None)
        self._proc = self.WNDPROC(self._wndproc)        # keep a reference for the lifetime of the window

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", wt.UINT), ("lpfnWndProc", self.WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                        ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                        ("lpszClassName", wt.LPCWSTR)]
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = TRAY_CLASS
        u32.RegisterClassW(ctypes.byref(wc))
        self.hwnd = u32.CreateWindowExW(0, TRAY_CLASS, f"{APP_NAME} tray {APP_DIR}", 0, 0, 0, 0, 0,
                                        None, None, hinst, None)
        self.taskbar_created = u32.RegisterWindowMessageW("TaskbarCreated")
        sm = u32.GetSystemMetrics
        self.hicon = u32.LoadImageW(None, self.icon_path, 1, sm(49), sm(50), 0x10)   # IMAGE_ICON, LR_LOADFROMFILE
        self.hbig = u32.LoadImageW(None, self.icon_path, 1, sm(11), sm(12), 0x10)    # large, for notifications
        self._add()
        self.ready.set()
        msg = wt.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))
        for h in (self.hicon, self.hbig):
            if h:
                u32.DestroyIcon(h)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        u32 = self.u32
        try:
            if msg == self.WM_TRAY:
                event = lparam & 0xFFFF
                if event in (0x0202, 0x0203):                 # left click / double click
                    self.app.call_soon(self.app.show_window)
                elif event == 0x0205:                         # right click
                    self._menu()
                elif event == 0x0405:                         # notification clicked
                    self.app.call_soon(self.app.show_window)
                return 0
            if msg == self.WM_REFRESH:
                self.s32.Shell_NotifyIconW(1, ctypes.byref(self._nid(0x04)))      # NIM_MODIFY tip
                return 0
            if msg == self.WM_BALLOON:
                with self.lock:
                    b, self.balloon = self.balloon, None
                if b:
                    nid = self._nid(0x10)                                         # NIF_INFO
                    nid.szInfoTitle, nid.szInfo = b
                    if self.hbig:                          # NIIF_USER | NIIF_LARGE_ICON needs a large icon
                        nid.dwInfoFlags, nid.hBalloonIcon = 0x04 | 0x20, self.hbig
                    else:
                        nid.dwInfoFlags, nid.hBalloonIcon = 0x04, self.hicon
                    self.last_notify_ok = bool(self.s32.Shell_NotifyIconW(1, ctypes.byref(nid)))
                return 0
            if msg == self.WM_SHOWAPP:
                self.app.call_soon(self.app.show_window)
                return 0
            if msg == self.taskbar_created:                   # Explorer restarted: put the icon back
                self._add()
                return 0
            if msg == 0x0010:                                 # WM_CLOSE
                u32.DestroyWindow(hwnd)
                return 0
            if msg == 0x0002:                                 # WM_DESTROY
                self.s32.Shell_NotifyIconW(2, ctypes.byref(self._nid(0)))        # NIM_DELETE
                u32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _menu(self):
        u32, wt = self.u32, self.wt
        with self.lock:
            items = list(self.menu_items)
        menu = u32.CreatePopupMenu()
        actions = {}
        for n, (label, action, flags) in enumerate(items, start=1):
            if action is None and not label:
                u32.AppendMenuW(menu, 0x0800, 0, None)                            # MF_SEPARATOR
            else:
                u32.AppendMenuW(menu, flags | (0x0001 if action is None else 0), n, label)  # MF_GRAYED if no action
                actions[n] = action
        u32.SetMenuDefaultItem(menu, 1, 0)
        pt = wt.POINT()
        u32.GetCursorPos(ctypes.byref(pt))
        u32.SetForegroundWindow(self.hwnd)
        cmd = u32.TrackPopupMenu(menu, 0x0100 | 0x0080 | 0x0002, pt.x, pt.y, 0, self.hwnd, None)
        u32.PostMessageW(self.hwnd, 0, 0, 0)                                      # WM_NULL (menu quirk)
        u32.DestroyMenu(menu)
        if cmd and actions.get(cmd):
            self.app.call_soon(actions[cmd])


class SingleInstance:
    """One Gamehost per folder (Windows): a second copy brings the first one to the front instead."""

    def __init__(self):
        import hashlib
        self.handle = None
        self.name = "Local\\IFL-Gamehost-" + hashlib.sha1(os.path.normcase(APP_DIR).encode()).hexdigest()[:16]

    def acquire(self, wait=0.0):
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = ctypes.c_void_p
        end = time.time() + wait
        while True:
            h = k32.CreateMutexW(None, False, self.name)
            if h and k32.GetLastError() != 183:          # ERROR_ALREADY_EXISTS
                self.handle = h
                return True
            if h:
                k32.CloseHandle(ctypes.c_void_p(h))
            if time.time() >= end:
                return False
            time.sleep(0.25)

    def release(self):
        if self.handle:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self.handle))
            self.handle = None

    @staticmethod
    def wake_other():
        u32 = ctypes.windll.user32
        u32.FindWindowW.restype = ctypes.c_void_p
        hwnd = u32.FindWindowW(TRAY_CLASS, f"{APP_NAME} tray {APP_DIR}")
        if hwnd:
            u32.PostMessageW(ctypes.c_void_p(hwnd), TrayIcon.WM_SHOWAPP, 0, 0)
        return bool(hwnd)


# ---------------------------------------------------------------- main window

class App:
    def __init__(self, root, minimized=False, single=None):
        self.root = root
        self.single = single            # the SingleInstance lock, released before a restart
        self.tray = None
        self.cfg, cfg_error = load_config()
        self.look = Look(root, self.cfg["settings"].get("theme", "dark"))
        self.instances = {}
        self.events = queue.Queue()
        self.selected = None
        self.autoscroll = tk.BooleanVar(value=True)
        self.closing = False
        self.node_version = None
        self.update_info = None         # a newer release, once found
        self._checking = False
        self._ips = lan_ips()
        os.makedirs(LOG_DIR, exist_ok=True)

        for srv in self.cfg["servers"]:
            srv.setdefault("id", self.new_id(srv["name"]))
            self.instances[srv["id"]] = Instance(srv)

        root.title(APP_NAME)
        root.geometry(f"{self.look.px(1180)}x{self.look.px(780)}")
        root.minsize(self.look.px(900), self.look.px(600))
        icon = self.look.crest(64)
        if icon:
            root.iconphoto(True, icon)
        self.build_ui()
        self.refresh_header()
        self.refresh_all()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self.drain_events)
        root.after(1000, self.tick)
        self.start_tray()
        root.bind("<Destroy>", lambda e: e.widget is root and self.stop_tray())

        if minimized:
            if self.tray:
                root.withdraw()
            else:
                root.iconify()
        if cfg_error:
            root.after(300, lambda: self.alert("Settings file", cfg_error, tone="warn"))
        for inst in self.instances.values():
            if inst.cfg.get("autostart") and self.gamecast_ok(self.gamecast_dir(inst)):
                self.start(inst, quiet=True)
        self.resume_after_restart()
        root.after(400, self.startup_checks)
        if self.cfg['settings'].get('check_updates', True):
            root.after(3000, lambda: self.check_updates(manual=False))
        if self.instances:
            self.select(next(iter(self.instances)))

    def call_soon(self, fn, *args):
        """Run fn(*args) on the Tk thread. Safe to call from worker threads."""
        self.events.put(("call", None, None, (fn, args)))

    # ------------------------------------------------------------ messages
    def alert(self, title, message, parent=None, tone=None):
        MessageDialog(self, title, message, [("OK", True, "solid")], parent=parent, tone=tone)

    def confirm(self, title, message, yes="Yes", no="Cancel", parent=None, tone=None):
        d = MessageDialog(self, title, message, [(yes, True, "primary"), (no, False, "ghost")],
                          parent=parent, tone=tone)
        return bool(d.result)

    # ------------------------------------------------------------ styles
    def apply_styles(self):
        L, P = self.look, self.look.P
        st = ttk.Style(self.root)
        st.theme_use("clam")
        field = P["bg"] if L.name == "dark" else P["surface-2"]
        st.configure(".", background=P["surface"], foreground=P["text"], fieldbackground=field,
                     bordercolor=P["border-2"], lightcolor=field, darkcolor=field, troughcolor=P["surface"],
                     selectbackground=P["accent"], selectforeground=P["solid-ink"] if L.name == "dark" else "#fff",
                     insertcolor=P["text"], font=L.f["ui"], arrowcolor=P["muted"], focuscolor=P["surface"])
        st.configure("Treeview", background=P["surface"], fieldbackground=P["surface"], foreground=P["text"],
                     rowheight=L.px(36), borderwidth=0, font=L.f["ui"])
        st.map("Treeview", background=[("selected", P["surface-3"])], foreground=[("selected", P["text"])])
        st.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        st.configure("Treeview.Heading", background=P["surface-2"], foreground=P["muted"], font=L.f["xs-b"],
                     relief="flat", borderwidth=0, padding=(L.px(10), L.px(9)), lightcolor=P["surface-2"],
                     darkcolor=P["surface-2"], bordercolor=P["border"])
        st.map("Treeview.Heading", background=[("active", P["surface-3"])])
        for o in ("Vertical", "Horizontal"):
            st.configure(f"{o}.TScrollbar", background=P["surface-3"], troughcolor=P["surface"],
                         bordercolor=P["surface"], lightcolor=P["surface-3"], darkcolor=P["surface-3"],
                         arrowcolor=P["muted"], gripcount=0, arrowsize=L.px(11), relief="flat")
            st.map(f"{o}.TScrollbar", background=[("active", P["border-2"])])
            st.configure(f"Console.{o}.TScrollbar", background=P["surface-3"], troughcolor=P["console"],
                         bordercolor=P["console"], lightcolor=P["surface-3"], darkcolor=P["surface-3"],
                         arrowcolor=P["muted"], gripcount=0, arrowsize=L.px(11))
        for w in ("TEntry", "TCombobox", "TSpinbox"):
            st.configure(w, fieldbackground=field, foreground=P["text"], bordercolor=P["border-2"],
                         lightcolor=field, darkcolor=field, padding=(L.px(8), L.px(5)), arrowcolor=P["muted"],
                         background=P["surface-2"], insertcolor=P["text"])
            st.map(w, bordercolor=[("focus", P["accent"])], lightcolor=[("focus", field)],
                   fieldbackground=[("readonly", field), ("disabled", P["surface-2"])],
                   foreground=[("disabled", P["muted"])], background=[("active", P["surface-3"])])
        st.configure("TCheckbutton", background=P["surface"], foreground=P["text-2"], font=L.f["ui"],
                     indicatorbackground=field, indicatorforeground="#ffffff", indicatorrelief="flat",
                     indicatormargin=(0, 0, L.px(8), 0), upperbordercolor=P["border-2"],
                     lowerbordercolor=P["border-2"])
        st.map("TCheckbutton", background=[("active", P["surface"])],
               indicatorbackground=[("selected", P["accent"]), ("active", P["surface-3"])],
               foreground=[("active", P["text"])])
        self.root.option_add("*TCombobox*Listbox.background", P["surface-2"])
        self.root.option_add("*TCombobox*Listbox.foreground", P["text"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", P["accent"])
        self.root.option_add("*TCombobox*Listbox.font", L.f["ui"])
        self.root.configure(bg=P["bg"])

    # ------------------------------------------------------------ ui
    def build_ui(self):
        L, P, px = self.look, self.look.P, self.look.px
        self.apply_styles()
        dark_titlebar(self.root, L.name == "dark")
        self.btns = {}
        self.root.bind("<Control-n>", lambda e: self.add_server())
        self.root.bind("<Control-i>", lambda e: self.import_servers())

        # -- top nav bar (header.nav)
        nav = tk.Frame(self.root, bg=P["nav"], height=px(55))
        nav.pack(fill="x")
        nav.pack_propagate(False)
        tk.Frame(self.root, bg=P["nav-line"], height=1).pack(fill="x")
        self.banner = tk.Frame(self.root, bg=P["surface-2"])   # "update available", packed when needed
        brand = tk.Frame(nav, bg=P["nav"], cursor="hand2")
        brand.pack(side="left", padx=(px(16), px(18)))
        crest = L.crest(px(44))
        if crest:
            tk.Label(brand, image=crest, bg=P["nav"]).pack(side="left", padx=(0, px(8)))
        wm = tk.Frame(brand, bg=P["nav"])
        wm.pack(side="left")
        wtop = tk.Frame(wm, bg=P["nav"])
        wtop.pack(anchor="w")
        tk.Label(wtop, text="IFL", font=L.f["wm"], fg=P["nav-ink"], bg=P["nav"], bd=0, pady=0).pack(side="left")
        tk.Label(wtop, text="GAMEHOST", font=L.f["wm"], fg=P["wordmark"], bg=P["nav"], bd=0, pady=0,
                 padx=px(3)).pack(side="left", padx=(px(1), 0))   # padx: room for the italic overhang
        tk.Label(wm, text="INTERNATIONAL FOOTBALL LEAGUE", font=L.f["xs-b"],
                 fg=P["nav-muted"], bg=P["nav"], bd=0, pady=0).pack(anchor="w", pady=(0, px(2)))

        right = tk.Frame(nav, bg=P["nav"])
        right.pack(side="right", padx=(0, px(14)))
        Pill(right, L, "☀" if L.name == "dark" else "☾", self.toggle_theme, kind="icon",
             bg=P["nav"]).pack(side="right")

        tabs = tk.Frame(nav, bg=P["nav"])
        tabs.pack(side="right", fill="y", padx=(0, px(12)))
        for text, cmd, on in (("Servers", None, True),
                              ("Update Gamecast", self.update_gamecast, False),
                              ("Logs", lambda: self.open_dir(LOG_DIR), False),
                              ("Settings", lambda: SettingsDialog(self), False),
                              ("GitHub", lambda: webbrowser.open(REPO_URL), False)):
            self._nav_tab(tabs, text, cmd, on)

        # -- server ticker (div.ticker)
        self.ticker = tk.Frame(self.root, bg=P["surface"], height=px(68))
        self.ticker.pack(fill="x")
        self.ticker.pack_propagate(False)
        tk.Frame(self.root, bg=P["border"], height=1).pack(fill="x")
        if self.update_info:
            self.show_banner()
        tk.Label(self.ticker, text="SERVERS", font=L.f["xs-b"], fg=P["text"], bg=P["surface"]
                 ).pack(side="left", padx=(px(16), px(12)))
        self.ticker_row = tk.Frame(self.ticker, bg=P["surface"])
        self.ticker_row.pack(side="left", fill="both", expand=True)
        self.tiles = {}

        # -- page
        page = tk.Frame(self.root, bg=P["bg"], padx=px(16))
        page.pack(fill="both", expand=True)

        head = tk.Frame(page, bg=P["bg"])
        head.pack(fill="x", pady=(px(18), px(12)))
        hl = tk.Frame(head, bg=P["bg"])
        hl.pack(side="left")
        self.crumb = tk.Label(hl, text="", font=L.f["sm-b"], fg=P["muted"], bg=P["bg"])
        self.crumb.pack(anchor="w")
        tk.Label(hl, text="SERVER CONTROL", font=L.f["h1"], fg=P["text"], bg=P["bg"], bd=0, pady=0
                 ).pack(anchor="w")
        hr = tk.Frame(head, bg=P["bg"])
        hr.pack(side="right", anchor="s", pady=(0, px(4)))
        self.chip = Pill(hr, L, "0 live", kind="chip", dot="muted", bg=P["bg"])
        self.chip.pack(side="right")
        self.btns["stopall"] = Pill(hr, L, "■  Stop all", self.stop_all, bg=P["bg"])
        self.btns["stopall"].pack(side="right", padx=(0, px(10)))
        self.btns["startall"] = Pill(hr, L, "▶  Start all", self.start_all, kind="primary", bg=P["bg"])
        self.btns["startall"].pack(side="right", padx=(0, px(8)))

        pane = tk.PanedWindow(page, orient="vertical", bg=P["bg"], bd=0, sashwidth=px(12), sashrelief="flat",
                              showhandle=False, opaqueresize=True)
        pane.pack(fill="both", expand=True, pady=(0, px(16)))

        # -- servers card
        card = Card(pane, L)
        b = card.body
        top = tk.Frame(b, bg=P["surface"])
        top.pack(fill="x", padx=px(14), pady=(px(12), px(10)))
        section_title(top, L, "Servers").pack(side="left")
        for key, text, cmd, kind in (("remove", "Remove", self.remove_server, "danger"),
                                     ("dup", "Duplicate", self.duplicate_server, "ghost"),
                                     ("edit", "Edit", self.edit_server, "ghost"),
                                     ("add", "＋  Add server", self.add_server, "solid"),
                                     ("import", "Import", lambda: self.import_servers(), "ghost")):
            self.btns[key] = Pill(top, L, text, cmd, kind=kind, small=True)
            self.btns[key].pack(side="right", padx=(px(6), 0))
        tk.Frame(b, bg=P["border"], height=1).pack(fill="x")
        tf = tk.Frame(b, bg=P["surface"])
        tf.pack(fill="both", expand=True, padx=(0, px(2)), pady=(0, px(8)))
        cols = ("status", "version", "port", "host", "url", "uptime", "pid", "data")
        self.tree = ttk.Treeview(tf, columns=cols, selectmode="browse")
        self.tree.heading("#0", text="SERVER", anchor="w")
        self.tree.column("#0", width=px(190), stretch=False)
        for c, t, w, stc in (("status", "STATUS", 110, False), ("version", "GAMECAST", 130, False),
                             ("port", "PORT", 70, False),
                             ("host", "LISTEN ON", 100, False), ("url", "NETWORK ADDRESS", 200, False),
                             ("uptime", "UPTIME", 90, False), ("pid", "PID", 70, False),
                             ("data", "DATA FOLDER", 260, True)):
            self.tree.heading(c, text=t, anchor="w")
            self.tree.column(c, width=px(w), stretch=stc, anchor="w")
        for state, key in STATE_COLOR.items():
            self.tree.tag_configure(state, foreground=P["text"] if state == "running" else P[key])
        self.tree.tag_configure("odd", background=blend(P["surface"], P["surface-2"], 0.6))
        self.tree.tag_configure("even", background=P["surface"])
        sb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(px(2), 0))
        sb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Double-1>", lambda e: self.edit_server())
        self.tree.bind("<Button-3>", self.context_menu)
        self.tree.bind("<Delete>", lambda e: self.remove_server())
        self.empty_note = tk.Label(tf, text="No servers yet. Click “＋ Add server” to make one, or “Import” to "
                                        "bring in leagues you already host.",
                                   font=L.f["ui"], fg=P["muted"], bg=P["surface"])
        pane.add(card, stretch="always", minsize=px(170), height=px(250))

        # -- console card
        ccard = Card(pane, L)
        cb = ccard.body
        ctop = tk.Frame(cb, bg=P["surface"])
        ctop.pack(fill="x", padx=px(14), pady=(px(12), px(10)))
        self.console_title = section_title(ctop, L, "Console")
        self.console_title.pack(side="left")
        self.console_state = Pill(ctop, L, "Offline", kind="chip", dot="muted")
        self.console_state.pack(side="left", padx=px(12))
        self.console_ver = Pill(ctop, L, "Gamecast 2.0", kind="chip", dot=P["accent"])
        self.console_ver.pack(side="left")
        for key, text, cmd, kind in (
                ("fw", "Firewall", lambda: self.with_sel(self.firewall), "ghost"),
                ("pw", "Admin password", lambda: self.with_sel(self.show_password), "ghost"),
                ("folder", "Data folder", lambda: self.with_sel(lambda i: self.open_dir(i.cfg["data_dir"])), "ghost"),
                ("open", "Open in browser", lambda: self.with_sel(self.open_browser), "ghost"),
                ("restart", "↻  Restart", lambda: self.with_sel(self.restart), "ghost"),
                ("stop", "■  Stop", lambda: self.with_sel(self.stop), "danger"),
                ("start", "▶  Start", lambda: self.with_sel(self.start), "primary")):
            if key == "fw" and not IS_WIN:
                continue
            self.btns[key] = Pill(ctop, L, text, cmd, kind=kind, small=True)
            self.btns[key].pack(side="right", padx=(px(6), 0))
        tk.Frame(cb, bg=P["border"], height=1).pack(fill="x")
        lf = tk.Frame(cb, bg=P["console"])
        lf.pack(fill="both", expand=True)
        foot = tk.Frame(cb, bg=P["surface"])
        foot.pack(fill="x", padx=px(14), pady=px(8))
        Check(foot, self.look, "Follow output", self.autoscroll).pack(side="left")
        self._link(foot, "Open log file", self.open_log_file).pack(side="right")
        self._link(foot, "Clear", self.clear_log).pack(side="right", padx=px(16))
        self.log = tk.Text(lf, wrap="none", font=L.f["mono"], bg=P["console"], fg=P["console-ink"],
                           insertbackground=P["console-ink"], relief="flat", bd=0, state="disabled",
                           padx=px(12), pady=px(8), selectbackground=P["surface-3"], height=8)
        th = THEMES["dark"]
        self.log.tag_configure("err", foreground=th["bad"])
        self.log.tag_configure("ok", foreground=th["good"])
        self.log.tag_configure("meta", foreground=th["link"])
        self.log.tag_configure("time", foreground=blend(th["muted"], P["console"], 0.35))
        ysb = ttk.Scrollbar(lf, orient="vertical", command=self.log.yview, style="Console.Vertical.TScrollbar")
        xsb = ttk.Scrollbar(lf, orient="horizontal", command=self.log.xview, style="Console.Horizontal.TScrollbar")
        self.log.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
        xsb.pack(side="bottom", fill="x")
        ysb.pack(side="right", fill="y")
        self.log.pack(fill="both", expand=True)
        pane.add(ccard, stretch="always", minsize=px(200))

        # -- context menu
        menu_kw = dict(tearoff=0, bg=P["surface-2"], fg=P["text"], activebackground=P["surface-3"],
                       activeforeground=P["text"], bd=0, relief="flat", font=L.f["ui"])
        self.ctx = tk.Menu(self.root, **menu_kw)
        self.ctx.add_command(label="Start", command=lambda: self.with_sel(self.start))
        self.ctx.add_command(label="Stop", command=lambda: self.with_sel(self.stop))
        self.ctx.add_command(label="Restart", command=lambda: self.with_sel(self.restart))
        self.ctx.add_separator()
        self.ctx.add_command(label="Open in browser", command=lambda: self.with_sel(self.open_browser))
        self.ctx.add_command(label="Copy local address", command=lambda: self.with_sel(lambda i: self.copy_url(i, False)))
        self.ctx.add_command(label="Copy network address", command=lambda: self.with_sel(lambda i: self.copy_url(i, True)))
        self.ctx.add_command(label="Open data folder", command=lambda: self.with_sel(lambda i: self.open_dir(i.cfg["data_dir"])))
        self.ctx.add_separator()
        self.ctx.add_command(label="Edit…", command=self.edit_server)
        self.ctx.add_command(label="Duplicate…", command=self.duplicate_server)
        self.ctx.add_command(label="Remove", command=self.remove_server)

    def _nav_tab(self, parent, text, cmd, on):
        L, P, px = self.look, self.look.P, self.look.px
        bg = blend(P["nav"], "#ffffff", 0.035) if on else P["nav"]
        f = tk.Frame(parent, bg=bg, cursor="" if on else "hand2")
        f.pack(side="left", fill="y")
        lbl = tk.Label(f, text=text, font=L.f["ui-b"], fg=P["nav-ink"] if on else P["nav-muted"], bg=bg,
                       padx=px(13))
        lbl.pack(fill="both", expand=True)
        tk.Frame(f, bg=P["tab-line"] if on else bg, height=px(3)).pack(fill="x", side="bottom")
        if cmd:
            lbl.bind("<Enter>", lambda e: lbl.config(fg=P["nav-ink"]))
            lbl.bind("<Leave>", lambda e: lbl.config(fg=P["nav-muted"]))
            lbl.bind("<Button-1>", lambda e: cmd())

    def _link(self, parent, text, cmd):
        P = self.look.P
        lbl = tk.Label(parent, text=text, font=self.look.f["sm-b"], fg=P["link"], bg=parent.cget("bg"),
                       cursor="hand2")
        lbl.bind("<Button-1>", lambda e: cmd())
        lbl.bind("<Enter>", lambda e: lbl.config(fg=P["text"]))
        lbl.bind("<Leave>", lambda e: lbl.config(fg=P["link"]))
        return lbl

    def toggle_theme(self):
        name = "light" if self.look.name == "dark" else "dark"
        self.cfg["settings"]["theme"] = name
        self.save()
        self.look.set_theme(name)
        for w in self.root.winfo_children():
            w.destroy()
        self.build_ui()
        self.refresh_header()
        self.tiles = {}
        self.refresh_all()
        if self.selected in self.instances:
            self.tree.selection_set(self.selected)
        self.reload_log()

    def center(self, win):
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_reqheight()) // 3
        win.geometry(f"+{max(0, x)}+{max(0, y)}")

    def refresh_header(self):
        self.node_version = self.detect_node()
        parts = ["INTERNATIONAL FOOTBALL LEAGUE", f"GAMEHOST {APP_VERSION}"]
        have = [k for k in VERSIONS if self.gamecast_ok(self.shared_dir(k))]
        parts.append("GAMECAST " + " + ".join(k.upper() for k in have) + " INSTALLED" if have
                     else "GAMECAST NOT DOWNLOADED")
        parts.append(f"NODE {self.node_version}" if self.node_version else "NODE.JS NOT FOUND")
        ok = self.node_version and (have or any(i.cfg.get("gamecast_dir") for i in self.instances.values()))
        self.crumb.config(text="   /   ".join(parts), fg=self.look.P["muted"] if ok else self.look.P["bad"])

    # ------------------------------------------------------------ refresh
    def refresh_all(self):
        self.refresh_tree()
        self.refresh_ticker()
        self.update_buttons()

    def status_text(self, inst):
        if inst.state == "crashed" and inst.exit_code is not None:
            return f"Crashed ({inst.exit_code})"
        return STATE_LABEL[inst.state]

    def refresh_tree(self):
        existing = set(self.tree.get_children())
        ips = self._ips
        for n, (sid, inst) in enumerate(self.instances.items()):
            c = inst.cfg
            host = c["host"]
            if host in ANY_HOSTS and ips:
                url = f"http://{ips[0]}:{c['port']}"
            elif host in ANY_HOSTS or host.startswith("127."):
                url = f"http://localhost:{c['port']}"
            else:
                url = f"http://{host}:{c['port']}"
            up = fmt_uptime(time.time() - inst.started_at) if inst.started_at and inst.alive else "—"
            pid = inst.proc.pid if inst.alive else "—"
            vals = ("●  " + self.status_text(inst), self.version_text(c), c["port"], host, url, up, pid,
                    c["data_dir"])
            tags = (inst.state, "odd" if n % 2 else "even")
            if sid in existing:
                self.tree.item(sid, text="  " + c["name"], values=vals, tags=tags)
                existing.discard(sid)
            else:
                self.tree.insert("", "end", iid=sid, text="  " + c["name"], values=vals, tags=tags)
        for sid in existing:
            self.tree.delete(sid)
        if self.instances:
            self.empty_note.place_forget()
        else:
            self.empty_note.place(relx=0.5, rely=0.55, anchor="center")

    def refresh_ticker(self):
        L, P, px = self.look, self.look.P, self.look.px
        if list(self.tiles) != list(self.instances):
            for t in self.tiles.values():
                t["frame"].destroy()
            self.tiles = {}
            for sid, inst in self.instances.items():
                self.tiles[sid] = self._make_tile(sid)
        for sid, inst in self.instances.items():
            t = self.tiles[sid]
            cur = sid == self.selected
            bg = P["surface-2"] if cur else P["surface"]
            for w in t["bgs"]:
                w.config(bg=bg)
            t["line"].config(bg=P["tab-line"] if cur else bg)
            name = inst.cfg["name"].upper()
            t["name"].config(text=name if len(name) <= 16 else name[:15] + "…")
            t["dot"].config(fg=P[STATE_COLOR[inst.state]])
            t["port"].config(text=f"PORT {inst.cfg['port']}  ·  {inst.cfg['host']}")
            ver, own = self.server_version(inst.cfg)
            t["badge"].config(text=ver.upper() + ("*" if own else ""), bg=self.version_color(ver))
            up = fmt_uptime(time.time() - inst.started_at) if inst.started_at and inst.alive else ""
            st = self.status_text(inst).upper() + (f"  {up}" if up and inst.state == "running" else "")
            t["state"].config(text=st, fg=P["live"] if inst.state == "running" else P[STATE_COLOR[inst.state]])
        live = sum(1 for i in self.instances.values() if i.state == "running")
        total = len(self.instances)
        self.chip.set(text=f"{live} of {total} live" if total else "No servers",
                      dot="good" if live else "muted")
        self.update_tray()

    def _make_tile(self, sid):
        L, P, px = self.look, self.look.P, self.look.px
        fr = tk.Frame(self.ticker_row, bg=P["surface"], width=px(170), cursor="hand2")
        fr.pack(side="left", fill="y")
        fr.pack_propagate(False)
        sep = tk.Frame(self.ticker_row, bg=P["border"], width=1)
        sep.pack(side="left", fill="y")
        inner = tk.Frame(fr, bg=P["surface"])
        inner.pack(fill="both", expand=True, padx=px(12), pady=(px(8), 0))
        r1 = tk.Frame(inner, bg=P["surface"])
        r1.pack(anchor="w")
        dot = tk.Label(r1, text="●", font=L.f["sm-b"], bg=P["surface"])
        dot.pack(side="left")
        name = tk.Label(r1, text="", font=L.f["tile"], fg=P["text"], bg=P["surface"])
        name.pack(side="left", padx=(px(4), 0))
        r2 = tk.Frame(inner, bg=P["surface"])
        r2.pack(anchor="w", pady=(px(1), px(1)))
        badge = tk.Label(r2, text="", font=L.f["xs-b"], fg=P["nav"], padx=px(4), pady=0, bd=0)
        badge.pack(side="left", padx=(0, px(6)))
        port = tk.Label(r2, text="", font=L.f["xs-b"], fg=P["muted"], bg=P["surface"])
        port.pack(side="left")
        state = tk.Label(inner, text="", font=L.f["xs-b"], bg=P["surface"])
        state.pack(anchor="w")
        line = tk.Frame(fr, height=px(3), bg=P["surface"])
        line.pack(side="bottom", fill="x")
        widgets = [fr, inner, r1, r2, dot, name, port, state]
        for w in widgets + [badge]:
            w.bind("<Button-1>", lambda e, s=sid: self.select(s))
            w.bind("<Double-1>", lambda e, s=sid: (self.select(s), self.edit_server()))
            w.bind("<Button-3>", lambda e, s=sid: (self.select(s), self.ctx.tk_popup(e.x_root, e.y_root)))
        return {"frame": fr, "sep": sep, "bgs": widgets, "line": line, "dot": dot, "name": name,
                "port": port, "state": state, "badge": badge, "r2": r2}

    def update_buttons(self):
        inst = self.instances.get(self.selected)
        has = inst is not None
        running = has and inst.state in ("starting", "running", "stopping", "restarting")
        for k in ("edit", "dup", "remove", "open", "folder", "pw", "fw"):
            if k in self.btns:
                self.btns[k].set(enabled=has)
        self.btns["remove"].set(enabled=has and not inst.alive)
        self.btns["start"].set(enabled=has and not running)
        self.btns["stop"].set(enabled=bool(running and inst.state != "stopping"))
        self.btns["restart"].set(enabled=has and inst.state in ("running", "starting"))
        anyrun = any(i.state in ("starting", "running", "restarting") for i in self.instances.values())
        anystopped = any(i.state in ("stopped", "crashed") for i in self.instances.values())
        self.btns["stopall"].set(enabled=anyrun)
        self.btns["startall"].set(enabled=anystopped)
        if has:
            self.console_state.set(text=self.status_text(inst), dot=STATE_COLOR[inst.state])
            self.console_state.pack(side="left", padx=self.look.px(12))
            ver, _own = self.server_version(inst.cfg)
            self.console_ver.set(text=self.version_text(inst.cfg, long=True), dot=self.version_color(ver))
            self.console_ver.pack(side="left")
        else:
            self.console_state.pack_forget()
            self.console_ver.pack_forget()

    def select(self, sid):
        if sid in self.instances:
            self.tree.selection_set(sid)
            self.tree.see(sid)
            self.on_select()

    def on_select(self, _e=None):
        sel = self.tree.selection()
        sid = sel[0] if sel else None
        if sid != self.selected:
            self.selected = sid
            self.reload_log()
        self.refresh_ticker()
        self.update_buttons()

    def context_menu(self, e):
        row = self.tree.identify_row(e.y)
        if row:
            self.select(row)
            self.ctx.tk_popup(e.x_root, e.y_root)

    def with_sel(self, fn):
        inst = self.instances.get(self.selected)
        if inst:
            fn(inst)

    # ------------------------------------------------------------ log view
    @staticmethod
    def line_tag(line):
        low = line.lower()
        if line.startswith("──"):
            return "meta"
        if "error" in low or "eaddrinuse" in low or "exception" in low:
            return "err"
        if "is live on" in low:
            return "ok"
        return None

    def _insert_line(self, stamped):
        ts, _, msg = stamped.partition("] ")
        self.log.insert("end", ts + "] ", "time")
        self.log.insert("end", msg + "\n", self.line_tag(msg))

    def reload_log(self):
        inst = self.instances.get(self.selected)
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        if inst:
            self.console_title.label.config(text=f"CONSOLE — {inst.cfg['name'].upper()}")
            for line in inst.lines:
                self._insert_line(line)
        else:
            self.console_title.label.config(text="CONSOLE")
        self.log.config(state="disabled")
        self.log.see("end")

    def append_log(self, inst, line):
        stamped = time.strftime("[%H:%M:%S] ") + line
        inst.lines.append(stamped)
        if inst.logf:
            try:
                inst.logf.write(time.strftime("%Y-%m-%d ") + stamped + "\n")
                inst.logf.flush()
            except OSError:
                pass
        if inst.id == self.selected:
            self.log.config(state="normal")
            self._insert_line(stamped)
            n = int(self.log.index("end-1c").split(".")[0])
            if n > LOG_LINES:
                self.log.delete("1.0", f"{n - LOG_LINES}.0")
            self.log.config(state="disabled")
            if self.autoscroll.get():
                self.log.see("end")

    def meta(self, inst, text):
        self.append_log(inst, "── " + text)

    def clear_log(self):
        inst = self.instances.get(self.selected)
        if inst:
            inst.lines.clear()
            self.reload_log()

    def log_path(self, inst):
        return os.path.join(LOG_DIR, f"{inst.id}.log")

    def open_log_file(self):
        inst = self.instances.get(self.selected)
        if inst:
            p = self.log_path(inst)
            if os.path.exists(p):
                open_path(p)
            else:
                self.alert("No log yet", "This server has no log file yet. Start it first.")

    # ------------------------------------------------------------ config helpers
    def new_id(self, name):
        base = slugify(name)
        taken = {s.get("id") for s in self.cfg["servers"]}
        sid, n = base, 2
        while sid in taken:
            sid, n = f"{base}-{n}", n + 1
        return sid

    def default_data_dir(self, name):
        return os.path.join(APP_DIR, "servers", slugify(name), "data")

    def save(self):
        save_config(self.cfg)

    def port_conflict(self, port, host, exclude=None):
        for s in self.cfg["servers"]:
            if s["id"] != exclude and s["port"] == port and hosts_overlap(s["host"], host):
                return s
        return None

    def find_free_port(self, start, host, exclude=None):
        for p in list(range(max(1, start), 65536)) + list(range(1024, max(1, start))):
            if not self.port_conflict(p, host, exclude) and not port_in_use(p, host or "0.0.0.0"):
                return p
        return None

    def shared_dir(self, version="2.0"):
        """Gamehost's shared copy of a Gamecast version."""
        v = VERSIONS.get(version, VERSIONS["2.0"])
        return self.cfg["settings"].get(v["setting"]) or os.path.join(APP_DIR, v["folder"])

    def gamecast_dir(self, inst=None):
        cfg = inst.cfg if isinstance(inst, Instance) else inst
        if cfg and cfg.get("gamecast_dir"):
            return cfg["gamecast_dir"]
        return self.shared_dir(cfg.get("version", "2.0") if cfg else "2.0")

    def server_version(self, cfg):
        """(version label, uses its own folder?) for a server config, e.g. ("v1", False)."""
        if cfg.get("gamecast_dir"):
            return gamecast_label(cfg["gamecast_dir"]) if self.gamecast_ok(cfg["gamecast_dir"]) else "?", True
        return cfg.get("version", "2.0"), False

    def version_color(self, ver):
        """Badge colour: the site's blue for 2.0, trophy gold for v1."""
        P = self.look.P
        return {"2.0": P["accent"], "v1": P["gold"]}.get(ver, P["muted"])

    def version_text(self, cfg, long=False):
        ver, own = self.server_version(cfg)
        name = VERSIONS[ver]["label"] if long and ver in VERSIONS else ver
        return f"{name} · own copy" if own else name

    def gamecast_ok(self, d=None):
        return os.path.isfile(os.path.join(d or self.cfg["settings"]["gamecast_dir"], "server.js"))

    def node_exe(self):
        n = self.cfg["settings"]["node"]
        return shutil.which(n) or (n if os.path.isfile(n) else None)

    def detect_node(self):
        exe = self.node_exe()
        if not exe:
            return None
        try:
            out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10,
                                 creationflags=NO_WINDOW).stdout.strip()
            return out or None
        except (OSError, subprocess.SubprocessError):
            return None

    # ------------------------------------------------------------ server CRUD
    def _add(self, srv):
        srv["id"] = self.new_id(srv["name"])
        self.cfg["servers"].append(srv)
        self.instances[srv["id"]] = Instance(srv)
        self.save()
        self.refresh_all()
        self.select(srv["id"])
        if self.needs_install(srv):
            self.update_gamecast([srv.get("version", "2.0")])

    def needs_install(self, cfg):
        """True if the server runs on a shared Gamecast version that isn't downloaded yet."""
        return not cfg.get("gamecast_dir") and not self.gamecast_ok(self.gamecast_dir(cfg))

    def add_server(self):
        n = len(self.cfg["servers"]) + 1
        name = "League" if n == 1 else f"League {n}"
        while any(s["name"].lower() == name.lower() for s in self.cfg["servers"]):
            n += 1
            name = f"League {n}"
        srv = dict(SERVER_DEFAULTS, name=name, data_dir=self.default_data_dir(name))
        srv["port"] = self.find_free_port(3000, "0.0.0.0") or 3000
        d = ServerDialog(self, srv, "Add server")
        if d.result:
            srv.update(d.result)
            self._add(srv)

    def edit_server(self):
        inst = self.instances.get(self.selected)
        if not inst:
            return
        before = dict(inst.cfg)
        d = ServerDialog(self, inst.cfg, f"Edit {inst.cfg['name']}")
        if d.result:
            inst.cfg.update(d.result)
            self.save()
            self.refresh_all()
            self.reload_log()
            changed = any(before.get(k) != inst.cfg.get(k) for k in d.result
                          if k not in ("name", "autostart", "auto_restart"))
            missing = self.needs_install(inst.cfg)
            if changed and inst.alive and self.confirm(
                    "Restart server?", f"“{inst.cfg['name']}” is running. Restart it now to use the new settings?",
                    yes="Restart"):
                if missing:   # stop now, install, then start on the new version
                    self.stop(inst)
                    self.update_gamecast([inst.cfg.get("version", "2.0")], then=lambda: self.start_when_stopped(inst))
                else:
                    self.restart(inst)
            elif missing:
                self.update_gamecast([inst.cfg.get("version", "2.0")])

    def duplicate_server(self):
        inst = self.instances.get(self.selected)
        if not inst:
            return
        srv = dict(inst.cfg)
        srv.pop("id", None)
        srv["name"] = inst.cfg["name"] + " copy"
        srv["data_dir"] = self.default_data_dir(srv["name"])
        srv["port"] = self.find_free_port(inst.cfg["port"] + 1, srv["host"]) or srv["port"]
        srv["password"] = ""
        d = ServerDialog(self, srv, "Duplicate server")
        if d.result:
            srv.update(d.result)
            self._add(srv)

    def remove_server(self):
        inst = self.instances.get(self.selected)
        if not inst:
            return
        if inst.alive:
            return self.alert("Server is running", "Stop the server before removing it.", tone="warn")
        if not self.confirm("Remove server", f"Remove “{inst.cfg['name']}” from Gamehost?\n\n"
                                             f"Its data folder is kept:\n{inst.cfg['data_dir']}",
                            yes="Remove", tone="bad"):
            return
        self.cfg["servers"] = [s for s in self.cfg["servers"] if s["id"] != inst.id]
        del self.instances[inst.id]
        self.selected = None
        self.save()
        self.refresh_all()
        self.reload_log()
        kids = self.tree.get_children()
        if kids:
            self.select(kids[0])

    # ------------------------------------------------------------ process control
    def start(self, inst, quiet=False):
        if inst.alive:
            return
        if inst.restart_job:
            self.root.after_cancel(inst.restart_job)
            inst.restart_job = None

        def fail(msg):
            self.meta(inst, "Could not start: " + msg.replace("\n", " "))
            if quiet:
                inst.state = "crashed"
            else:
                self.alert("Could not start", f"“{inst.cfg['name']}” did not start.\n\n{msg}", tone="bad")
            self.refresh_all()

        node = self.node_exe()
        if not node:
            return fail("Node.js was not found. Install Node.js 18 or newer, or set its location in Settings.")
        gdir = self.gamecast_dir(inst)
        if not self.gamecast_ok(gdir):
            if not quiet and not inst.cfg.get("gamecast_dir"):
                self.ensure_installed(inst.cfg, then=lambda: self.start(inst))
                return
            label = self.version_text(inst.cfg, long=True)
            return fail(f"{label} is not in {gdir}.\nUse “Update Gamecast”, or pick its folder in Edit.")
        c = inst.cfg
        other = next((i for i in self.instances.values() if i is not inst and i.alive
                      and i.cfg["port"] == c["port"] and hosts_overlap(i.cfg["host"], c["host"])), None)
        if other:
            return fail(f"Port {c['port']} is in use by “{other.cfg['name']}”.")
        if port_in_use(c["port"], c["host"]):
            return fail(f"Port {c['port']} is already in use by another program. Pick another port in Edit.")
        try:
            os.makedirs(c["data_dir"], exist_ok=True)
        except OSError as e:
            return fail(f"Could not create the data folder:\n{e}")

        env = os.environ.copy()
        env.update({
            "PORT": str(c["port"]),
            "HOST": c["host"],
            "IFL_DATA_DIR": os.path.abspath(c["data_dir"]),
            "IFL_API_RATE": str(c["api_rate"]),
            "IFL_VIDEO_MAX_MB": str(c["video_max_mb"]),
            "NO_COLOR": "1",
            "FORCE_COLOR": "0",
        })
        if c["password"]:
            env["IFL_ADMIN_PASSWORD"] = c["password"]
        else:
            env.pop("IFL_ADMIN_PASSWORD", None)
        try:
            extra = [a.strip('"') for a in shlex.split(c["extra_args"], posix=False)] if c["extra_args"] else []
        except ValueError as e:
            return fail(f"Extra arguments could not be read: {e}")
        cmd = [node, "-r", SHIM_FILE, "server.js"] + extra

        try:
            inst.logf = open(self.log_path(inst), "a", encoding="utf-8")
        except OSError:
            inst.logf = None
        self.meta(inst, f"Starting on port {c['port']} ({c['host']}) · data: {c['data_dir']}")
        try:
            inst.proc = subprocess.Popen(
                cmd, cwd=gdir, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, creationflags=NO_WINDOW | NEW_GROUP)
        except OSError as e:
            if inst.logf:
                inst.logf.close()
                inst.logf = None
            return fail(str(e))
        inst.state = "starting"
        inst.run_dir = gdir
        inst.want_running = True
        inst.started_at = time.time()
        inst.exit_code = None
        threading.Thread(target=self.reader, args=(inst.id, inst.proc), daemon=True).start()
        self.refresh_all()

    def reader(self, sid, proc):
        for raw in iter(proc.stdout.readline, b""):
            self.events.put(("line", sid, proc, raw.decode("utf-8", "replace").rstrip("\r\n")))
        code = proc.wait()
        self.events.put(("exit", sid, proc, code))

    def stop(self, inst, restart=False):
        if inst.restart_job:
            self.root.after_cancel(inst.restart_job)
            inst.restart_job = None
            if not inst.alive:
                inst.state = "stopped"
                self.refresh_all()
                return
        if not inst.alive:
            return
        inst.want_running = False
        inst.restart_after_stop = restart
        if inst.state == "stopping":
            return
        inst.state = "stopping"
        inst.stop_deadline = time.time() + self.cfg["settings"]["stop_timeout"]
        self.meta(inst, "Restarting…" if restart else "Stopping (saving the league)…")
        try:
            inst.proc.stdin.write(b"stop\n")
            inst.proc.stdin.flush()
            inst.proc.stdin.close()
        except OSError:
            pass
        self.refresh_all()

    def start_when_stopped(self, inst, tries=150):
        if inst.alive and tries > 0:
            self.root.after(200, lambda: self.start_when_stopped(inst, tries - 1))
        elif inst.id in self.instances:
            self.start(inst)

    def restart(self, inst):
        if inst.alive:
            self.stop(inst, restart=True)
        else:
            self.start(inst)

    def start_all(self):
        for inst in self.instances.values():
            if inst.state in ("stopped", "crashed"):
                self.start(inst, quiet=True)

    def stop_all(self):
        for inst in self.instances.values():
            if inst.alive or inst.restart_job:
                self.stop(inst)

    def on_exit(self, inst, code):
        inst.exit_code = code
        expected = inst.state == "stopping" or not inst.want_running
        self.meta(inst, f"Server stopped (exit code {code})." if expected
                  else f"Server exited unexpectedly (exit code {code}).")
        if inst.logf:
            inst.logf.close()
            inst.logf = None
        inst.proc = None
        inst.started_at = None
        if expected:
            inst.state = "stopped"
            if inst.restart_after_stop:
                inst.restart_after_stop = False
                self.start(inst, quiet=True)
        else:
            inst.state = "crashed"
            now = time.time()
            while inst.restart_times and now - inst.restart_times[0] > 120:
                inst.restart_times.popleft()
            if inst.cfg.get("auto_restart") and not self.closing:
                if len(inst.restart_times) >= 5:
                    self.meta(inst, "Crashed 5 times in 2 minutes; not restarting again. Check the log above.")
                    self.tray_notify(f"{inst.cfg['name']} stopped", "It crashed 5 times in 2 minutes, so Gamehost "
                                     "stopped restarting it. Open Gamehost to see its console.")
                else:
                    inst.restart_times.append(now)
                    inst.state = "restarting"
                    self.meta(inst, "Restarting in 3 seconds…")
                    inst.restart_job = self.root.after(3000, lambda: self._auto_restart(inst))
                    self.tray_notify(f"{inst.cfg['name']} crashed", "Gamehost is restarting it.")
        self.refresh_all()

    def _auto_restart(self, inst):
        inst.restart_job = None
        if inst.state == "restarting":
            self.start(inst, quiet=True)

    def drain_events(self):
        try:
            for _ in range(2000):
                kind, sid, proc, payload = self.events.get_nowait()
                if kind == "call":
                    fn, args = payload
                    try:
                        fn(*args)
                    except tk.TclError:
                        pass            # its window was closed meanwhile
                    continue
                inst = self.instances.get(sid)
                if not inst or inst.proc is not proc:
                    continue
                if kind == "line":
                    self.append_log(inst, payload)
                    if inst.state == "starting" and "is live on" in payload:
                        inst.state = "running"
                        if inst.cfg["host"] in ANY_HOSTS:
                            hint = firewall_hint(inst.cfg["port"])
                            if hint:
                                self.meta(inst, hint)
                        self.refresh_all()
                else:
                    self.on_exit(inst, payload)
        except queue.Empty:
            pass
        self.root.after(100, self.drain_events)

    def tick(self):
        now = time.time()
        st = self.cfg['settings']
        if st.get('check_updates', True) and now - st.get('last_update_check', 0) > UPDATE_EVERY:
            self.check_updates(manual=False)
        for inst in self.instances.values():
            if inst.state == "stopping" and inst.alive and inst.stop_deadline and now > inst.stop_deadline:
                self.meta(inst, "Did not stop in time; force-closing it.")
                inst.stop_deadline = None
                try:
                    inst.proc.kill()
                except OSError:
                    pass
        self.refresh_tree()
        self.refresh_ticker()
        self.root.after(1000, self.tick)

    # ------------------------------------------------------------ actions
    def local_url(self, inst):
        h = inst.cfg["host"]
        host = "localhost" if h in ANY_HOSTS or h.startswith("127.") else (f"[{h}]" if ":" in h else h)
        return f"http://{host}:{inst.cfg['port']}"

    def open_browser(self, inst):
        webbrowser.open(self.local_url(inst))

    def copy_url(self, inst, network):
        url = self.local_url(inst)
        if network:
            ips = lan_ips()
            if inst.cfg["host"] in ANY_HOSTS and ips:
                url = f"http://{ips[0]}:{inst.cfg['port']}"
        self.root.clipboard_clear()
        self.root.clipboard_append(url)

    def open_dir(self, d):
        if not os.path.isdir(d):
            if not self.confirm("Folder missing", f"{d}\n\ndoes not exist yet. Create it?", yes="Create"):
                return
            os.makedirs(d, exist_ok=True)
        open_path(d)

    def show_password(self, inst):
        pw, source = inst.cfg["password"], "Set in Gamehost"
        if not pw:
            try:
                with open(os.path.join(inst.cfg["data_dir"], "config.json"), encoding="utf-8-sig") as f:
                    pw = json.load(f).get("adminPassword", "")
                source = "From the data folder's config.json"
            except (OSError, ValueError):
                pw = ""
        if not pw:
            return self.alert("No admin password yet",
                              "Gamecast makes one the first time the server starts. Start it and check again, "
                              "or set one in Edit.")
        d = Dialog(self, "Admin password", heading=f"{inst.cfg['name']} admin")
        P = self.look.P
        tk.Label(d.body, text=source.upper(), font=self.look.f["sm-b"], fg=P["muted"], bg=P["surface"]
                 ).pack(anchor="w")
        e = ttk.Entry(d.body, width=34, font=self.look.f["mono"])
        e.insert(0, pw)
        e.config(state="readonly")
        e.pack(fill="x", pady=(self.look.px(8), 0))

        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(pw)
            cb.set(text="Copied")
        d.add_button("Close", d.destroy)
        cb = d.add_button("Copy", copy, kind="primary")
        d.show()

    def firewall(self, inst):
        name = f"IFL Gamecast - {inst.cfg['name']}"
        port = inst.cfg["port"]
        if not self.confirm(
                "Allow through firewall",
                f"Add a Windows Firewall rule so other devices can reach “{inst.cfg['name']}” on TCP port {port}?"
                "\n\nThe rule applies to private and domain networks. Windows will ask for administrator approval.",
                yes="Add rule"):
            return
        q = name.replace("'", "''")
        script = (f"$n = '{q}'; Get-NetFirewallRule -DisplayName $n -ErrorAction SilentlyContinue | "
                  f"Remove-NetFirewallRule; New-NetFirewallRule -DisplayName $n -Direction Inbound "
                  f"-Protocol TCP -LocalPort {port} -Action Allow -Profile Private,Domain | Out-Null")
        if run_elevated_powershell(script):
            self.meta(inst, f"Requested firewall rule “{name}” for TCP port {port}.")
        else:
            self.alert("Firewall", "The firewall rule was not added (the request was cancelled).", tone="warn")

    def startup_file(self):
        return os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup",
                            "IFL Gamehost.cmd")

    def set_login_start(self, on):
        path = self.startup_file()
        if on:
            pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
            if not os.path.exists(pyw):
                pyw = sys.executable
            with open(path, "w", encoding="utf-8") as f:
                f.write(f'@echo off\r\nstart "" "{pyw}" "{os.path.abspath(__file__)}" --minimized\r\n')
        elif os.path.exists(path):
            os.remove(path)

    # ------------------------------------------------------------ gamecast download
    # ------------------------------------------------------------ importing existing servers
    def startup_checks(self):
        """On a first launch, offer to import leagues already on this PC, then to download Gamecast."""
        if self.window_hidden():
            return
        if self.instances:
            return self._maybe_offer_download()

        def job():
            try:
                found = scan_for_gamecast(default_scan_roots())
                for f in found:
                    f["running"] = port_in_use(f["port"], f["host"])
            except Exception:
                found = []
            self.call_soon(self._offer_import, found)
        threading.Thread(target=job, daemon=True).start()

    def _offer_import(self, found):
        if not self.instances and found:
            n = len(found)
            names = ", ".join(f["name"] for f in found[:4]) + (" …" if n > 4 else "")
            if self.confirm("Existing servers found",
                            f"Found {n} Gamecast server{'s' if n != 1 else ''} on this computer ({names}).\n\n"
                            "Import them into Gamehost?", yes="Review and import", no="Not now"):
                self.import_servers(found)
        self._maybe_offer_download()

    def _maybe_offer_download(self):
        if not self.instances or any(self.needs_install(i.cfg) and i.cfg.get("version", "2.0") == "2.0"
                                     for i in self.instances.values()):
            if not self.gamecast_ok(self.shared_dir("2.0")):
                self.first_run_prompt()

    def unique_name(self, base, taken):
        name, n = base, 2
        while name.lower() in taken:
            name, n = f"{base} {n}", n + 1
        taken.add(name.lower())
        return name

    def import_servers(self, found=None):
        d = ImportDialog(self, found)
        if not d.result:
            return
        r = d.result
        taken = {s["name"].lower() for s in self.cfg["servers"]}
        planned_ports = []          # (port, host) of servers planned in this import
        plan, notes = [], []
        for item in r["items"]:
            name = self.unique_name(item["name"], taken)
            port, host = item["port"], item["host"]

            def clash(p):
                return self.port_conflict(p, host) or any(p == q and hosts_overlap(host, h) for q, h in planned_ports)
            if clash(port):
                new = next((p for p in range(port + 1, 65536) if not clash(p)), port)
                notes.append(f"{name}: port {port} was taken by another Gamehost server, so it now uses {new}. "
                             "Update any router port forward or links.")
                port = new
            planned_ports.append((port, host))
            gdir = item["install"] if r["own_code"] and item["install"] else ""
            ver = item["version"] if item["version"] in VERSIONS else "2.0"
            data_dir = item["data_dir"]
            if r["copy"]:
                data_dir = self.default_data_dir(name)
                k = 2
                while os.path.exists(data_dir) and os.listdir(data_dir):
                    data_dir = self.default_data_dir(f"{name}-{k}")
                    k += 1
            plan.append({"item": item, "name": name, "port": port, "host": host, "gamecast_dir": gdir,
                         "data_dir": data_dir, "version": ver})
            if item["running"]:
                notes.append(f"{name}: its port was in use when Gamehost looked, so it is probably still running "
                             "outside Gamehost. Stop that copy before starting it here.")
            if item.get("service"):
                notes.append(f"{name} is also run by the “{item['service']}” service. Turn it off with: "
                             f"sudo systemctl disable --now {item['service']}")
            if not gdir and not self.gamecast_ok(self.shared_dir(ver)):
                notes.append(f"{name} runs on Gamehost's shared {VERSIONS[ver]['label']}, which isn't installed "
                             "yet. Gamehost offers to download it when you start the server.")

        if not r["copy"]:
            return self._finish_import(plan, r, notes)

        win = TaskWindow(self, "Import servers")

        def out(line):
            self.call_soon(win.write, line)

        def job():
            ok = True
            for p in plan:
                src = p["item"]["data_dir"]
                try:
                    size = folder_size(src)
                    out(f"Copying {p['name']} ({size / 1048576:.1f} MB)\n  from {src}\n  to   {p['data_dir']}")
                    shutil.copytree(src, p["data_dir"], dirs_exist_ok=True)
                except (OSError, shutil.Error) as e:
                    out(f"  Failed: {e}")
                    p["failed"] = True
                    ok = False
            self.call_soon(lambda: (win.finish(ok), self._finish_import(plan, r, notes)))
        threading.Thread(target=job, daemon=True).start()

    def _finish_import(self, plan, r, notes):
        done = []
        for p in plan:
            if p.get("failed"):
                notes.append(f"{p['name']} was not imported because copying its data failed.")
                continue
            srv = dict(SERVER_DEFAULTS, name=p["name"], port=p["port"], host=p["host"], password="",
                       data_dir=os.path.normpath(p["data_dir"]), gamecast_dir=p["gamecast_dir"],
                       version=p["version"])
            srv["id"] = self.new_id(srv["name"])
            self.cfg["servers"].append(srv)
            self.instances[srv["id"]] = Instance(srv)
            code = (f"its own Gamecast {p['item']['version']} folder" if p["gamecast_dir"]
                    else f"Gamehost's shared {VERSIONS[p['version']]['label']}")
            where = "a copy of its data" if r["copy"] else "its data where it is"
            done.append(f"•  {p['name']}: port {p['port']}, using {code} and {where}")
            if r["drop_shortcuts"]:
                for lnk in p["item"].get("shortcuts", []):
                    if not os.path.exists(lnk):
                        continue
                    keep = os.path.join(APP_DIR, "removed-startup-shortcuts")
                    try:
                        os.makedirs(keep, exist_ok=True)
                        os.replace(lnk, os.path.join(keep, os.path.basename(lnk)))
                        notes.append(f"Moved the start-at-login shortcut “{os.path.basename(lnk)}” to "
                                     f"{keep} (move it back to the Startup folder to restore it).")
                    except OSError as e:
                        notes.append(f"Could not remove the shortcut {lnk}: {e}")
        if not done:
            if notes:
                self.alert("Nothing imported", "\n\n".join(notes), tone="warn")
            return
        self.save()
        self.refresh_all()
        self.select(self.cfg["servers"][-1]["id"])
        msg = "\n".join(done)
        if notes:
            msg += "\n\n" + "\n\n".join(notes)
        self.alert(f"Imported {len(done)} server{'s' if len(done) != 1 else ''}", msg,
                   tone="warn" if notes else "good")

    def source(self):
        """The chosen download source for Gamecast (a SOURCES key)."""
        s = self.cfg["settings"].get("source")
        return s if s in SOURCES else "github"

    def repo_url(self, version):
        return repo_url(version, self.source())

    def ask_download(self, title, message):
        """Ask whether to download Gamecast, and from which source (remembered). True to go ahead."""
        order = sorted(SOURCES, key=lambda k: k != self.source())      # the current source first
        buttons = [(SOURCES[k]["label"], k, "ghost" if n else "primary") for n, k in enumerate(order)]
        pick = MessageDialog(self, title, message, buttons + [("Not now", None, "ghost")]).result
        if not pick:
            return False
        if pick != self.source():
            self.cfg["settings"]["source"] = pick
            self.save()
        return True

    def first_run_prompt(self):
        if self.ask_download("Get Gamecast",
                             "Gamecast is not downloaded yet.\n\nDownload it now into\n"
                             f"{self.cfg['settings']['gamecast_dir']}?\n\n"
                             "Choose where to download it from; both have the same files. If you already "
                             "have a copy, choose Not now and set its folder in Settings."):
            self.update_gamecast(["2.0"])

    def versions_in_use(self):
        """Shared Gamecast versions that are installed or that a server needs."""
        used = {i.cfg.get("version", "2.0") for i in self.instances.values() if not i.cfg.get("gamecast_dir")}
        have = {k for k in VERSIONS if self.gamecast_ok(self.shared_dir(k))}
        return [k for k in VERSIONS if k in used | have] or ["2.0"]

    def update_gamecast(self, versions=None, then=None):
        """Download or update Gamehost's shared Gamecast copies (default: every one installed or needed)."""
        versions = versions or self.versions_in_use()
        dirs = {k: self.shared_dir(k) for k in versions}
        busy = [i.cfg["name"] for i in self.instances.values()
                if i.alive and i.state != "stopping" and os.path.normcase(os.path.abspath(i.run_dir or self.gamecast_dir(i))) in
                {os.path.normcase(os.path.abspath(d)) for d in dirs.values()}]
        if busy:
            return self.alert("Stop servers first", "Stop these servers before updating their Gamecast copy:\n\n"
                              + "\n".join(busy), tone="warn")
        names = " and ".join(VERSIONS[k]["label"] for k in versions)
        source = self.source()
        win = TaskWindow(self, f"Install / update {names}")

        def out(line):
            self.call_soon(win.write, line)

        def job():
            ok = True
            for k, d in dirs.items():
                out(f"── {VERSIONS[k]['label']} ({repo_url(k, source)})")
                try:
                    ok = self._fetch_gamecast(d, out, k, source) and ok
                except Exception as e:  # report anything to the window
                    out(f"Error: {e}")
                    ok = False
                out("")
            self.call_soon(win.finish, ok)
            self.call_soon(self.refresh_header)
            self.call_soon(self.refresh_all)
            if ok and then:
                self.call_soon(then)
        threading.Thread(target=job, daemon=True).start()

    def ensure_installed(self, cfg, then=None):
        """Offer to download the shared Gamecast version a server needs. True if it's already there."""
        if cfg.get("gamecast_dir") or self.gamecast_ok(self.gamecast_dir(cfg)):
            return True
        ver = cfg.get("version", "2.0")
        v = VERSIONS[ver]
        if self.ask_download(f"Install {v['label']}?",
                             f"“{cfg['name']}” runs on {v['label']}, which isn't installed yet.\n\n"
                             f"Download it ({v['size']}) into\n{self.shared_dir(ver)}?\n\n"
                             "Choose where to download it from; both have the same files."):
            self.update_gamecast([ver], then=then)
        return False

    def _run(self, cmd, cwd, out):
        out("> " + " ".join(cmd))
        p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             creationflags=NO_WINDOW)
        for raw in iter(p.stdout.readline, b""):
            out(raw.decode("utf-8", "replace").rstrip())
        return p.wait() == 0

    def _use_source(self, git, gdir, out, version, source):
        """Point a git copy at the chosen source. Copies cloned from anywhere else (a fork) are left alone."""
        p = subprocess.run([git, "remote", "get-url", "origin"], cwd=gdir, capture_output=True, text=True,
                           creationflags=NO_WINDOW)
        origin = p.stdout.strip().rstrip("/").removesuffix(".git").lower()
        want = repo_url(version, source)
        if origin == want.lower():
            return True
        if origin not in {repo_url(version, s).lower() for s in SOURCES}:
            out(f"This copy has its own git remote ({p.stdout.strip() or 'none'}), so it updates from there.")
            return True
        return self._run([git, "remote", "set-url", "origin", want + ".git"], gdir, out)

    def _fetch_gamecast(self, gdir, out, version, source):
        repo, size = repo_url(version, source), VERSIONS[version]["size"]
        git = shutil.which("git")
        is_repo = os.path.isdir(os.path.join(gdir, ".git"))
        if git and is_repo:
            out(f"Updating {gdir} with git…")
            return self._use_source(git, gdir, out, version, source) and self._run([git, "pull", "--ff-only"], gdir, out)
        if git and os.path.isdir(gdir) and not os.listdir(gdir):
            os.rmdir(gdir)
        if git and not os.path.exists(gdir):
            out(f"Downloading with git into {gdir}…")
            os.makedirs(os.path.dirname(gdir) or ".", exist_ok=True)
            return self._run([git, "clone", "--depth", "1", repo + ".git", gdir], None, out)

        zip_url = repo + "/archive/HEAD.zip"
        out(f"Downloading {zip_url} ({size})…")
        with tempfile.TemporaryDirectory() as tmp:
            zpath = os.path.join(tmp, "gamecast.zip")
            done = last = 0
            # EZject refuses Python's default user agent, so say who is asking
            req = urllib.request.Request(zip_url, headers={"User-Agent": f"IFL-Gamehost/{APP_VERSION}"})
            with urllib.request.urlopen(req, timeout=60) as r, open(zpath, "wb") as f:
                while chunk := r.read(65536):
                    f.write(chunk)
                    done += len(chunk)
                    if done - last >= 5 * 1048576:
                        last = done
                        out(f"  {done // 1048576} MB")
            out("Extracting…")
            with zipfile.ZipFile(zpath) as z:
                z.extractall(tmp)
            root = next(os.path.join(tmp, d) for d in os.listdir(tmp)
                        if os.path.isdir(os.path.join(tmp, d)))
            os.makedirs(gdir, exist_ok=True)
            shutil.copytree(root, gdir, dirs_exist_ok=True)
        out(f"Installed in {gdir}. Data folders were not touched.")
        return True

    # ------------------------------------------------------------ tray and closing
    def start_tray(self):
        ico = os.path.join(ASSET_DIR, "IFL.ico")
        if not IS_WIN or not os.path.isfile(ico):
            return
        try:
            self.tray = TrayIcon(self, ico)
        except Exception:
            self.tray = None
        self.update_tray()

    def stop_tray(self):
        if self.tray:
            self.tray.stop()
            self.tray = None

    def window_hidden(self):
        try:
            return self.root.state() in ("withdrawn", "iconic")
        except tk.TclError:
            return True

    def show_window(self):
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(200, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def hide_to_tray(self):
        self.root.withdraw()
        st = self.cfg["settings"]
        if not st.get("tray_hint_shown"):
            st["tray_hint_shown"] = True
            self.save()
            self.tray.notify("Gamehost is still running",
                             "Your servers keep running. Click the IFL icon to open Gamehost, "
                             "or right-click it to quit.")

    def update_tray(self):
        """Keep the tray tooltip and menu in step with the servers."""
        if not self.tray:
            return
        insts = list(self.instances.values())
        live = sum(1 for i in insts if i.state == "running")
        tip = f"{APP_NAME} — {live} of {len(insts)} live" if insts else f"{APP_NAME} — no servers"
        items = [("Open Gamehost", self.show_window, 0), ("", None, 0)]
        for i in insts:
            ver = self.server_version(i.cfg)[0]
            label = f"{i.cfg['name']}  ·  {ver}  ·  {self.status_text(i)}"
            if i.state == "running":
                items.append((f"{label}  —  open in browser", lambda i=i: self.open_browser(i), 0))
            elif i.state in ("stopped", "crashed"):
                items.append((f"{label}  —  start", lambda i=i: self.start(i, quiet=True), 0))
            else:
                items.append((label, None, 0))
        if insts:
            items.append(("", None, 0))
        anyrun = any(i.state in ("starting", "running", "restarting") for i in insts)
        anystopped = any(i.state in ("stopped", "crashed") for i in insts)
        items.append(("Start all servers", self.start_all if anystopped else None, 0))
        items.append(("Stop all servers", self.stop_all if anyrun else None, 0))
        items.append(("", None, 0))
        if self.update_info:
            items.append((f"Update to Gamehost {version_str(self.update_info['version'])}…",
                          lambda: (self.show_window(), self.update_now()), 0))
        items.append(("Quit Gamehost", self.quit_app, 0))
        self.tray.set_state(tip, items)

    def tray_notify(self, title, text):
        """A desktop notification, only while the window is hidden (the window shows it otherwise)."""
        if self.tray and self.window_hidden():
            self.tray.notify(title, text)

    def on_close(self):
        if self.tray and self.cfg["settings"].get("close_to_tray", True):
            self.hide_to_tray()
        else:
            self.quit_app()

    def quit_app(self):
        running = [i for i in self.instances.values() if i.alive]
        if running:
            self.show_window()
            if not self.confirm("Stop servers and exit?",
                                f"{len(running)} server(s) are running. Stop them and exit?\n\n"
                                "Each league is saved before it stops.", yes="Stop and exit"):
                return
            self.closing = True
            self.stop_all()
            self.root.title(f"{APP_NAME} — stopping servers…")
            self._wait_then_exit(time.time() + self.cfg["settings"]["stop_timeout"] + 3)
        else:
            self.root.destroy()

    def _wait_then_exit(self, deadline, then=None):
        if any(i.alive for i in self.instances.values()) and time.time() < deadline:
            self.root.after(200, lambda: self._wait_then_exit(deadline, then))
            return
        for inst in self.instances.values():
            if inst.alive:
                try:
                    inst.proc.kill()
                except OSError:
                    pass
        if then:
            then()
        self.root.destroy()

    # ------------------------------------------------------------ Gamehost updates
    def check_updates(self, manual=False):
        """Ask GitHub for the newest Gamehost release (in the background)."""
        if self._checking:
            return
        self._checking = True
        self.cfg["settings"]["last_update_check"] = time.time()

        def job():
            info, err = None, None
            try:
                info = fetch_latest_release()
            except Exception as e:     # offline, rate-limited, …
                err = e
            self.call_soon(self._update_checked, info, err, manual)
        threading.Thread(target=job, daemon=True).start()

    def _update_checked(self, info, err, manual):
        self._checking = False
        self.save()
        if err or not info or not info["version"]:
            if manual:
                self.alert("Couldn't check for updates", f"GitHub didn't answer: {err or 'no release found'}",
                           tone="warn")
            return
        newer = info["version"] > parse_version(APP_VERSION)
        if newer and (manual or info["tag"] != self.cfg["settings"].get("skip_version")):
            self.update_info = info
            self.show_banner()
            self.update_tray()
            self.tray_notify("Gamehost update available",
                             f"Gamehost {version_str(info['version'])} is out. Open Gamehost to update.")
        elif manual:
            self.alert("Gamehost is up to date", f"You have Gamehost {APP_VERSION}, the newest release.",
                       tone="good")

    def show_banner(self):
        info = self.update_info
        if not info:
            return
        L, P, px = self.look, self.look.P, self.look.px
        b = self.banner
        for w in b.winfo_children():
            w.destroy()
        bg = P["surface-2"]
        b.config(bg=bg)
        tk.Frame(b, bg=P["accent"], width=px(4)).pack(side="left", fill="y")
        inner = tk.Frame(b, bg=bg)
        inner.pack(side="left", fill="x", expand=True, padx=px(14), pady=px(8))
        Pill(inner, L, "Update available", kind="chip", dot="accent", bg=bg).pack(side="left")
        tk.Label(inner, text=f"Gamehost {version_str(info['version'])}", font=L.f["ui-b"], fg=P["text"], bg=bg
                 ).pack(side="left", padx=(px(12), px(6)))
        when = f" · released {info['published']}" if info["published"] else ""
        tk.Label(inner, text=f"is out. You have {APP_VERSION}{when}.", font=L.f["ui"], fg=P["text-2"], bg=bg
                 ).pack(side="left")
        close = tk.Label(inner, text="✕", font=L.f["ui-b"], fg=P["muted"], bg=bg, cursor="hand2", padx=px(6))
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: self.hide_banner())
        self._link(inner, "Skip this version", self.skip_update).pack(side="right", padx=px(12))
        Pill(inner, L, "What's new", lambda: webbrowser.open(info["url"]), small=True, bg=bg
             ).pack(side="right", padx=(px(6), 0))
        Pill(inner, L, "Update now", self.update_now, kind="primary", small=True, bg=bg).pack(side="right")
        tk.Frame(b, bg=P["border"], height=1).place(relx=0, rely=1.0, relwidth=1, anchor="sw")
        if not b.winfo_ismapped():
            b.pack(fill="x", before=self.ticker)

    def hide_banner(self):
        self.banner.pack_forget()

    def skip_update(self):
        if self.update_info:
            self.cfg["settings"]["skip_version"] = self.update_info["tag"]
            self.save()
        self.update_info = None
        self.hide_banner()

    def update_now(self):
        info = self.update_info
        if not info:
            return
        if os.path.isdir(os.path.join(APP_DIR, ".git")):
            if self.confirm("Update with git",
                            "This copy of Gamehost is a git checkout, so it isn't updated in place. Run "
                            "git pull in its folder instead.\n\nOpen the release page?", yes="Open release page"):
                webbrowser.open(info["url"])
            return
        if not info.get("asset_url"):
            return webbrowser.open(info["url"])
        if not self.confirm(f"Update to Gamehost {version_str(info['version'])}?",
                            "Gamehost downloads the release from GitHub, checks it, and replaces its own files. "
                            "Your servers, leagues, settings and logs are kept, and the old files are backed up "
                            "in backups\\.\n\nRunning servers keep running until Gamehost restarts.",
                            yes="Update"):
            return
        win = TaskWindow(self, "Update Gamehost")

        def out(line):
            self.call_soon(win.write, line)

        def job():
            ok = False
            try:
                ok = install_update(info, APP_DIR, out)
            except Exception as e:
                out(f"Update failed: {e}\nNothing was changed that can't be restored from backups\\.")
            self.call_soon(win.finish, ok)
            if ok:
                self.call_soon(self._updated, win, info)
        threading.Thread(target=job, daemon=True).start()

    def _updated(self, win, info):
        self.update_info = None
        self.hide_banner()
        running = [i for i in self.instances.values() if i.alive]
        extra = (f"\n\n{len(running)} running server(s) stop for a moment and start again." if running else "")
        if self.confirm("Restart Gamehost?",
                        f"Gamehost {version_str(info['version'])} is installed. Restart now to use it?{extra}",
                        yes="Restart now", no="Later", parent=win):
            win.destroy()
            self.restart_app()

    def restart_app(self):
        """Close Gamehost and open it again, starting the servers that were running."""
        running = [i.id for i in self.instances.values() if i.alive or i.state in ("starting", "restarting")]
        try:
            with open(resume_file(), "w", encoding="utf-8") as f:
                json.dump({"servers": running, "time": time.time()}, f)
        except OSError:
            pass
        exe = sys.executable
        if IS_WIN:
            pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
            exe = pyw if os.path.exists(pyw) else exe
        cmd = [exe, os.path.join(APP_DIR, "gamehost.pyw"), "--restarted"]

        def relaunch():
            self.stop_tray()
            if self.single:
                self.single.release()
            flags = (0x00000008 | NEW_GROUP) if IS_WIN else 0     # DETACHED_PROCESS
            subprocess.Popen(cmd, cwd=APP_DIR, close_fds=True, creationflags=flags,
                             start_new_session=not IS_WIN)
        self.closing = True
        self.stop_all()
        self.root.title(f"{APP_NAME} — restarting…")
        self._wait_then_exit(time.time() + self.cfg["settings"]["stop_timeout"] + 3, then=relaunch)

    def resume_after_restart(self):
        """Start the servers that were running before an update restart."""
        path = resume_file()
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            os.remove(path)
        except (OSError, ValueError):
            return
        if time.time() - data.get("time", 0) > 600:
            return
        for sid in data.get("servers", []):
            inst = self.instances.get(sid)
            if inst and not inst.alive:
                self.start(inst, quiet=True)


def main():
    if IS_WIN:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("IFL.Gamehost")
        except (AttributeError, OSError):
            pass
    apply_pending_updates(APP_DIR)
    single = None
    if IS_WIN:
        single = SingleInstance()
        if not single.acquire(wait=20 if "--restarted" in sys.argv else 0):
            SingleInstance.wake_other()          # already running: bring that window up instead
            return
    load_private_fonts()
    root = tk.Tk()
    App(root, minimized="--minimized" in sys.argv, single=single)
    root.mainloop()


if __name__ == "__main__":
    main()
