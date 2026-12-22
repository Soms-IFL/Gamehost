"""The parts of IFL Gamehost that don't need a window: settings, finding and installing
Gamecast, updating Gamehost, and running the servers.

gamehost.pyw (the desktop app) and gamehost_web.py (the web panel, used by the Docker image)
each subclass Manager and add their own interface.
"""

import base64
import collections
import ctypes
import glob
import json
import os
import queue
import re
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
import zipfile

APP_NAME = "IFL Gamehost"
APP_VERSION = "1.4.0"
APP_REPO = "Soms-IFL/Gamehost"
UPDATE_API = f"https://api.github.com/repos/{APP_REPO}/releases/latest"
# Updates are only downloaded from GitHub (release files redirect to its download hosts).
UPDATE_HOSTS = {"github.com", "api.github.com", "codeload.github.com", "objects.githubusercontent.com",
                "release-assets.githubusercontent.com"}
UPDATE_EVERY = 12 * 3600
APP_DIR = os.path.dirname(os.path.abspath(__file__))
ASSET_DIR = os.path.join(APP_DIR, "assets")
# Settings, leagues, logs and Gamecast copies. The Docker image puts them on a volume.
STATE_DIR = os.path.abspath(os.environ.get("GAMEHOST_DATA") or APP_DIR)
CONFIG_FILE = os.path.join(STATE_DIR, "gamehost.json")
SHIM_FILE = os.path.join(APP_DIR, "gamehost_shim.js")
LOG_DIR = os.path.join(STATE_DIR, "logs")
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
    "gamecast_dir": os.path.join(STATE_DIR, "Gamecast"),
    "gamecast_v1_dir": os.path.join(STATE_DIR, "Gamecast-v1"),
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
    own = os.path.normcase(os.path.abspath(os.path.join(STATE_DIR, "Gamecast")))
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
        self.line_count = 0         # lines ever added, so the web panel can ask for the new ones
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


# ---------------------------------------------------------------- running the servers

class Manager:
    """The configured servers and their processes, without any interface.

    Everything here runs on one thread, the one that calls handle_event(); worker threads hand
    results over with call_soon(). A subclass provides the interface through the hooks below."""

    def __init__(self):
        self.cfg, self.cfg_error = load_config()
        self.instances = {}
        self.events = queue.Queue()
        self.closing = False
        os.makedirs(LOG_DIR, exist_ok=True)
        for srv in self.cfg["servers"]:
            srv.setdefault("id", self.new_id(srv["name"]))
            self.instances[srv["id"]] = Instance(srv)

    # ------------------------------------------------------------ hooks for the interface
    def after(self, ms, fn):
        """Run fn() on the manager's thread in ms milliseconds. Returns a job for after_cancel."""
        raise NotImplementedError

    def after_cancel(self, job):
        raise NotImplementedError

    def alert(self, title, message, parent=None, tone=None):
        raise NotImplementedError

    def open_task(self, title):
        """Show a long job. Returns an object with write(line) and finish(ok)."""
        raise NotImplementedError

    def ensure_installed(self, cfg, then=None):
        """Get the shared Gamecast version a server needs, then call then(). True if it's already there."""
        raise NotImplementedError

    def refresh_header(self):
        pass

    def refresh_all(self):
        pass

    def tray_notify(self, title, text):
        pass

    # ------------------------------------------------------------ events and console
    def handle_event(self, event):
        kind, sid, proc, payload = event
        if kind == "call":
            fn, args = payload
            fn(*args)
            return
        inst = self.instances.get(sid)
        if not inst or inst.proc is not proc:
            return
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

    def append_log(self, inst, line):
        """Keep a console line and write it to the log file. Returns it with its time."""
        stamped = time.strftime("[%H:%M:%S] ") + line
        inst.lines.append(stamped)
        inst.line_count += 1
        if inst.logf:
            try:
                inst.logf.write(time.strftime("%Y-%m-%d ") + stamped + "\n")
                inst.logf.flush()
            except OSError:
                pass
        return stamped

    def force_overdue_stops(self):
        """Kill servers that were asked to stop and didn't within the stop timeout."""
        now = time.time()
        for inst in self.instances.values():
            if inst.state == "stopping" and inst.alive and inst.stop_deadline and now > inst.stop_deadline:
                self.meta(inst, "Did not stop in time; force-closing it.")
                inst.stop_deadline = None
                try:
                    inst.proc.kill()
                except OSError:
                    pass

    # ------------------------------------------------------------ servers and Gamecast copies
    def call_soon(self, fn, *args):
        """Run fn(*args) on the Tk thread. Safe to call from worker threads."""
        self.events.put(("call", None, None, (fn, args)))

    def meta(self, inst, text):
        self.append_log(inst, "── " + text)

    def log_path(self, inst):
        return os.path.join(LOG_DIR, f"{inst.id}.log")

    def new_id(self, name):
        base = slugify(name)
        taken = {s.get("id") for s in self.cfg["servers"]}
        sid, n = base, 2
        while sid in taken:
            sid, n = f"{base}-{n}", n + 1
        return sid

    def default_data_dir(self, name):
        return os.path.join(STATE_DIR, "servers", slugify(name), "data")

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
        return self.cfg["settings"].get(v["setting"]) or os.path.join(STATE_DIR, v["folder"])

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

    def needs_install(self, cfg):
        """True if the server runs on a shared Gamecast version that isn't downloaded yet."""
        return not cfg.get("gamecast_dir") and not self.gamecast_ok(self.gamecast_dir(cfg))

    def start(self, inst, quiet=False):
        if inst.alive:
            return
        if inst.restart_job:
            self.after_cancel(inst.restart_job)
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
        env.pop("GAMEHOST_PASSWORD", None)      # the web panel's own password is not the server's business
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
            self.after_cancel(inst.restart_job)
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
            self.after(200, lambda: self.start_when_stopped(inst, tries - 1))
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
                    inst.restart_job = self.after(3000, lambda: self._auto_restart(inst))
                    self.tray_notify(f"{inst.cfg['name']} crashed", "Gamehost is restarting it.")
        self.refresh_all()

    def _auto_restart(self, inst):
        inst.restart_job = None
        if inst.state == "restarting":
            self.start(inst, quiet=True)

    def source(self):
        """The chosen download source for Gamecast (a SOURCES key)."""
        s = self.cfg["settings"].get("source")
        return s if s in SOURCES else "github"

    def repo_url(self, version):
        return repo_url(version, self.source())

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
        win = self.open_task(f"Install / update {names}")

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
