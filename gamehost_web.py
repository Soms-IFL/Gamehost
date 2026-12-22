"""IFL Gamehost web panel: manage Gamecast servers from a browser, with no desktop needed.

This is what the Docker image runs. It does the same job as the desktop app (gamehost.pyw) on top
of the same gamehost_core.Manager, and needs only Python 3 and Node.js 18 or newer.

Settings come from environment variables:

  GAMEHOST_PASSWORD   password for the panel (made up and saved to web-password.txt if unset)
  GAMEHOST_HOST       address the panel listens on (default 127.0.0.1; the Docker image uses 0.0.0.0)
  GAMEHOST_PORT       port the panel listens on (default 8080)
  GAMEHOST_PORTS      ports leagues may use, e.g. 3000-3009 (default: any)
  GAMEHOST_DATA       folder for settings, leagues, logs and Gamecast (default: this folder)

compose.yaml also sets GAMEHOST_CONTROL, and the settings in Container below, so that the panel can
change its container's ports and limits.
"""

import hashlib
import heapq
import hmac
import http.server
import ipaddress
import itertools
import json
import os
import posixpath
import queue
import re
import secrets
import signal
import sys
import threading
import time
import traceback
import urllib.parse
import zoneinfo

from gamehost_core import (
    APP_DIR, APP_NAME, APP_VERSION, SERVER_DEFAULTS, SOURCES, STATE_DIR, STATE_LABEL, VERSIONS,
    Instance, Manager, gamecast_label, port_in_use)

WEB_DIR = os.path.join(APP_DIR, "web")
PASSWORD_FILE = os.path.join(STATE_DIR, "web-password.txt")
SESSION_DAYS = 30
LOGIN_TRIES, LOGIN_WINDOW = 10, 60      # wrong passwords allowed per address, per this many seconds
MAX_BODY = 64 * 1024
COOKIE = "gamehost_session"


class Problem(Exception):
    """Something to tell the person using the panel."""


class NeedsConfirm(Exception):
    """The request goes ahead only if it is sent again with confirmed: true."""


def parse_ports(text):
    """'3000-3009,4000' -> a sorted list of ports; None if there is no limit."""
    ports = set()
    for part in (text or "").replace(" ", "").split(","):
        if part:
            lo, _, hi = part.partition("-")
            lo, hi = int(lo), int(hi or lo)
            if not 1 <= lo <= hi <= 65535:
                raise ValueError(part)
            ports.update(range(lo, hi + 1))
    return sorted(ports) or None


def move_ports(servers, ports, panel_port):
    """New ports, by server id, for the servers whose port isn't one of ports. None if they don't fit."""
    taken = {s["port"] for s in servers} | {panel_port}
    free = (p for p in ports if p not in taken)
    moves = {}
    for s in sorted(servers, key=lambda s: s["port"]):
        if s["port"] not in ports:
            moves[s["id"]] = next(free, None)
    return None if None in moves.values() else moves


def inside_state_dir(path):
    try:
        root = os.path.realpath(STATE_DIR)
        return os.path.commonpath([root, os.path.realpath(path)]) == root
    except ValueError:                   # another drive
        return False


class Task:
    """A Gamecast download, shown in the panel while it runs."""

    def __init__(self, title):
        self.title, self.lines, self.state = title, [], "running"

    def write(self, line):
        self.lines = (self.lines + [line])[-300:]

    def finish(self, ok):
        self.state = "done" if ok else "failed"
        print(f"{self.title}: {self.state}", flush=True)
        if not ok:
            print("\n".join(self.lines[-20:]), flush=True)


class Container:
    """The Docker container's own settings: ports, limits and so on.

    A container can't change these about itself, so the panel leaves a request for docker-helper.sh,
    which writes them to .env and recreates the container. See that script for the files."""

    MAX_PORTS = 200                      # Docker runs a process or two for every published port

    def __init__(self, folder, panel_port):
        self.request = os.path.join(folder, "request", "request")
        self.status = os.path.join(folder, "status")
        self.inside_port = panel_port    # the panel's port inside the container, whatever is published
        self.env = {k: os.environ.get(k, "") for k in (
            "PANEL_PORT", "PANEL_BIND", "LEAGUE_BIND", "TZ", "STOP_GRACE", "MEMORY_LIMIT", "CPU_LIMIT",
            "RESTART_POLICY")}
        self.env["LEAGUE_PORTS"] = os.environ.get("GAMEHOST_PORTS", "")

    def helper_ready(self):
        try:
            return time.time() - os.path.getmtime(os.path.join(self.status, "alive")) < 15
        except OSError:
            return False

    def last(self):
        """The last request as {id, state, message}, or None. Its file goes once it has been dealt with."""
        try:
            with open(os.path.join(self.status, "result"), encoding="utf-8", errors="replace") as f:
                first, _, message = f.read(4000).partition("\n")
                old = time.time() - os.fstat(f.fileno()).st_mtime > 3600
            rid, _, state = first.partition(" ")
            result = {"id": rid, "state": state, "message": message.strip()}
        except OSError:
            result, old = None, True
        try:
            with open(self.request, encoding="utf-8") as f:
                rid = f.readline().strip().removeprefix("ID=")
        except OSError:
            return None if old else result
        if result and result["id"] == rid:
            if result["state"] in ("done", "failed"):
                self.forget()            # it can hold the new password
            return result
        return {"id": rid, "state": "applying", "message": ""}

    def forget(self):
        try:
            os.remove(self.request)
        except OSError:
            pass

    def form(self):
        """The current settings, as the form shows them."""
        env = self.env
        lo, _, hi = env["LEAGUE_PORTS"].partition("-")
        memory = re.fullmatch(r"(\d+)([bkmg]?)b?", env["MEMORY_LIMIT"].lower())
        scale = {"": 1, "b": 1, "k": 1024, "m": 1024 ** 2, "g": 1024 ** 3}
        grace = re.fullmatch(r"(\d+)s", env["STOP_GRACE"])
        return {
            "panel_port": env["PANEL_PORT"], "panel_bind": env["PANEL_BIND"].rstrip(":"),
            "league_from": lo, "league_to": hi or lo, "league_bind": env["LEAGUE_BIND"].rstrip(":"),
            "tz": env["TZ"], "stop_grace": int(grace[1]) if grace else 45,
            "memory": int(memory[1]) * scale[memory[2]] // 1024 ** 2 if memory else 0,
            "cpus": env["CPU_LIMIT"] or "0", "at_boot": env["RESTART_POLICY"] != "no", "password": "",
        }

    def check(self, c, stop_timeout):
        """Check the form. Returns the settings as .env has them; the password only if there is a new one."""
        def text(key):
            v = c.get(key, "")
            if not isinstance(v, (str, int, float)):
                raise Problem("The form has a value Gamehost can't use.")
            return str(v).strip()

        def number(key, label, lo, hi):
            v = text(key)
            if not re.fullmatch(r"[0-9]{1,7}", v) or not lo <= int(v) <= hi:
                raise Problem(f"{label} must be a whole number from {lo} to {hi}.")
            return int(v)

        def address(key, label):
            v = text(key)
            try:
                return f"{ipaddress.IPv4Address(v)}:" if v else ""
            except ValueError:
                raise Problem(f"{label} must be an IPv4 address of the computer running Docker, such as "
                              "127.0.0.1, or empty.") from None

        panel = number("panel_port", "The panel's port", 1, 65535)
        lo = number("league_from", "The first league port", 1024, 65535)
        hi = number("league_to", "The last league port", 1024, 65535)
        if hi < lo:
            raise Problem("The last league port is lower than the first.")
        if hi - lo >= self.MAX_PORTS:
            raise Problem(f"That's {hi - lo + 1} league ports. The most is {self.MAX_PORTS}.")
        if lo <= panel <= hi:
            raise Problem(f"The panel's port, {panel}, can't be one of the league ports.")
        if lo <= self.inside_port <= hi:
            raise Problem(f"The league ports can't include {self.inside_port}: the panel uses it inside the "
                          "container.")
        tz = text("tz")
        zones = zoneinfo.available_timezones()
        if not re.fullmatch(r"[A-Za-z0-9_+/-]{1,64}", tz) or (zones and tz not in zones):
            raise Problem("Pick a time zone from the list, like America/New_York.")
        grace = number("stop_grace", "Time to shut down", 10, 600)
        if grace < stop_timeout + 5:
            raise Problem(f"Time to shut down must be at least {stop_timeout + 5} seconds: the stop timeout "
                          "in Settings plus 5, so every league can save.")
        memory = number("memory", "Memory limit", 0, 4000000)
        if 0 < memory < 256:
            raise Problem("The memory limit must be at least 256 MB, or 0 for no limit.")
        cpus = text("cpus")
        most = os.cpu_count() or 1
        if not re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,2})?", cpus) or not (
                float(cpus) == 0 or 0.1 <= float(cpus) <= most):
            raise Problem(f"The CPU limit must be from 0.1 to {most}, or 0 for no limit.")
        new = {
            "PANEL_PORT": str(panel), "PANEL_BIND": address("panel_bind", "The panel's address"),
            "LEAGUE_PORTS": f"{lo}-{hi}", "LEAGUE_BIND": address("league_bind", "The leagues' address"),
            "TZ": tz, "STOP_GRACE": f"{grace}s", "MEMORY_LIMIT": f"{memory}m" if memory else "0",
            "CPU_LIMIT": f"{float(cpus):g}", "RESTART_POLICY": "unless-stopped" if c.get("at_boot") else "no",
        }
        password = c.get("password") or ""
        if not isinstance(password, str) or len(password.encode("utf-8", "replace")) > 200 \
                or any(ch in "'\\" or not ch.isprintable() for ch in password):
            raise Problem("The panel password can't have ' or \\ in it, or be longer than 200 characters.")
        if password:
            new["GAMEHOST_PASSWORD"] = password
        return new

    def send(self, new):
        """Leave a request for the helper. Returns its id."""
        rid = secrets.token_hex(8)
        tmp = self.request + ".new"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(f"ID={rid}\n" + "".join(f"{k}={v}\n" for k, v in new.items()))
        os.replace(tmp, self.request)
        return rid


class WebManager(Manager):
    def __init__(self, ports=None, panel_port=None):
        super().__init__()
        if self.cfg_error:               # going on would overwrite the unreadable file at the next save
            raise SystemExit(self.cfg_error)
        self.ports = ports
        self.panel_port = panel_port
        folder = os.environ.get("GAMEHOST_CONTROL")
        self.container = Container(folder, panel_port) if folder else None
        self.boot = secrets.token_hex(4)
        self.task = None
        self.notices = []
        self.stop_requested = False
        self._jobs, self._cancelled, self._ids = [], set(), itertools.count()
        self.refresh_header()

    # ------------------------------------------------------------ Manager hooks
    def after(self, ms, fn):
        job = next(self._ids)
        heapq.heappush(self._jobs, (time.monotonic() + ms / 1000, job, fn))
        return job

    def after_cancel(self, job):
        self._cancelled.add(job)

    def alert(self, title, message, parent=None, tone=None):
        self.notices.append(message)

    def open_task(self, title):
        self.task = Task(title)
        return self.task

    def refresh_header(self):
        self.node_version = self.detect_node()

    def meta(self, inst, text):
        super().meta(inst, text)
        print(f"[{inst.cfg['name']}] {text}", flush=True)

    def ensure_installed(self, cfg, then=None):
        if not self.needs_install(cfg):
            return True
        self.update_gamecast([cfg.get("version", "2.0")], then=then)
        return False

    def update_gamecast(self, versions=None, then=None):
        if self.task and self.task.state == "running":
            return self.alert("Busy", "A Gamecast download is already running. Try again when it's done.")
        super().update_gamecast(versions, then)

    def start(self, inst, quiet=False):
        # a download or a delayed restart can call this after the server was removed
        if not self.closing and self.instances.get(inst.id) is inst:
            super().start(inst, quiet)

    def find_free_port(self, start, host, exclude=None):
        if not self.ports:
            return super().find_free_port(start, host, exclude)
        return next((p for p in self.ports if p != self.panel_port
                     and not self.port_conflict(p, host, exclude) and not port_in_use(p, host)), None)

    # ------------------------------------------------------------ main loop
    def run(self):
        """Run until stop_requested, then stop every server and return."""
        self.fit_ports()
        self.check_container()
        waiting = [i for i in self.instances.values() if i.cfg.get("autostart")]
        missing = sorted({i.cfg.get("version", "2.0") for i in waiting if self.needs_install(i.cfg)})
        for inst in waiting:
            if not self.needs_install(inst.cfg):
                self.start(inst, quiet=True)
        if missing:
            late = [i for i in waiting if self.needs_install(i.cfg)]
            self.update_gamecast(missing, then=lambda: [self.start(i, quiet=True) for i in late])
        deadline = None
        while True:
            if self.stop_requested and not self.closing:
                self.closing = True
                deadline = time.monotonic() + self.cfg["settings"]["stop_timeout"] + 3
                self.stop_all()
            if self.closing and (time.monotonic() > deadline
                                 or not any(i.proc for i in self.instances.values())):
                break
            self._step()
        for inst in self.instances.values():
            if inst.alive:
                inst.proc.kill()

    def fit_ports(self):
        """Move servers whose port isn't published (any more) to one that is."""
        moves = self.ports and move_ports(self.cfg["servers"], self.ports, self.panel_port)
        if moves is None:
            print("There are more servers than league ports. Allow more ports.", flush=True)
        for sid, port in (moves or {}).items():
            inst = self.instances[sid]
            self.meta(inst, f"Port {inst.cfg['port']} isn't a league port any more; moved to port {port}.")
            inst.cfg["port"] = port
        if moves:
            self.save()

    def check_container(self):
        if self.container:
            self.container.last()                    # removes a finished request, signed in or not
            self.after(5000, self.check_container)

    def _step(self):
        now = time.monotonic()
        while self._jobs and self._jobs[0][0] <= now:
            _, job, fn = heapq.heappop(self._jobs)
            if job in self._cancelled:
                self._cancelled.discard(job)
            else:
                self._guard(fn)
        self._guard(self.force_overdue_stops)
        try:
            event = self.events.get(timeout=0.2)
            for _ in range(2000):
                self._guard(self.handle_event, event)
                event = self.events.get_nowait()
        except queue.Empty:
            pass

    @staticmethod
    def _guard(fn, *args):
        try:
            fn(*args)
        except Exception:                # one bad event must not take the servers down
            traceback.print_exc()

    def ask(self, fn, *args):
        """Run fn(*args) on the manager's thread and return its result. For the HTTP threads."""
        box = queue.Queue(1)

        def job():
            self.notices = []
            try:
                box.put((fn(*args), None))
            except Exception as e:
                box.put((None, e))
        self.call_soon(job)
        try:
            result, error = box.get(timeout=30)
        except queue.Empty:
            raise Problem("Gamehost is busy. Try again in a moment.") from None
        if error:
            raise error
        return result

    # ------------------------------------------------------------ what the panel shows
    def state(self, server=None, after=0, boot=None):
        now = time.time()
        rows = []
        for i in self.instances.values():
            rows.append({
                "id": i.id, "name": i.cfg["name"], "port": i.cfg["port"], "state": i.state,
                "label": f"Crashed ({i.exit_code})" if i.state == "crashed" and i.exit_code is not None
                else STATE_LABEL[i.state],
                "uptime": int(now - i.started_at) if i.started_at else None,
                "version": self.version_text(i.cfg), "autostart": bool(i.cfg.get("autostart")),
            })
        out = {
            "app": APP_VERSION, "boot": self.boot, "node": self.node_version, "servers": rows,
            "versions": {k: {"label": v["label"], "about": v["about"], "size": v["size"],
                             "installed": self.gamecast_ok(self.shared_dir(k))} for k, v in VERSIONS.items()},
            "task": self.task and {"title": self.task.title, "state": self.task.state, "lines": self.task.lines},
            "container": self.container and self.container.last(),
        }
        inst = self.instances.get(server)
        if inst:
            if boot != self.boot or after > inst.line_count:
                after = 0
            new = min(inst.line_count - after, len(inst.lines))
            out["log"] = {"server": inst.id, "next": inst.line_count, "reset": after == 0,
                          "lines": list(inst.lines)[-new:] if new else []}
        return out

    # ------------------------------------------------------------ what the panel does
    def action(self, name, data):
        fn = getattr(self, "do_" + name, None)
        if not fn:
            raise Problem("Unknown action.")
        result = fn(data) or {}
        if self.notices:
            raise Problem("\n\n".join(self.notices))
        return result

    def _inst(self, data):
        inst = self.instances.get(data.get("id"))
        if not inst:
            raise Problem("That server no longer exists. Reload the page.")
        return inst

    def do_start(self, data):
        self.start(self._inst(data))

    def do_stop(self, data):
        self.stop(self._inst(data))

    def do_restart(self, data):
        inst = self._inst(data)
        if inst.alive and self.needs_install(inst.cfg):     # switched to a version that isn't here yet
            self.stop(inst)
            self.ensure_installed(inst.cfg, then=lambda: self.start_when_stopped(inst))
        else:
            self.restart(inst)

    def do_start_all(self, data):
        self.start_all()

    def do_stop_all(self, data):
        self.stop_all()

    def do_clear_log(self, data):
        self._inst(data).lines.clear()

    def do_update_gamecast(self, data):
        version = data.get("version")
        if version is not None and version not in VERSIONS:
            raise Problem("Unknown Gamecast version.")
        self.update_gamecast([version] if version else None)

    def do_password(self, data):
        inst = self._inst(data)
        password = inst.cfg["password"]
        if not password:
            try:
                with open(os.path.join(inst.cfg["data_dir"], "config.json"), encoding="utf-8-sig") as f:
                    password = json.load(f).get("adminPassword", "")
            except (OSError, ValueError):
                pass
        if not password:
            raise Problem("There is no admin password yet. Gamecast makes one the first time the server "
                          "starts, or you can set one in Edit.")
        return {"password": password}

    def do_new_server(self, data):
        """Starting values for the Add form."""
        names = {s["name"].lower() for s in self.cfg["servers"]}
        name = next(n for n in itertools.chain(["League"], (f"League {i}" for i in itertools.count(2)))
                    if n.lower() not in names)
        port = self.find_free_port(3000, "0.0.0.0")
        if not port:
            raise Problem("Every port leagues may use is taken. " + (
                "Allow more in Settings, under Docker container, or remove a server." if self.container
                else "Allow more ports (GAMEHOST_PORTS), or remove a server."))
        return {"config": dict(SERVER_DEFAULTS, name=name, port=port, autostart=True,
                               data_dir="")}

    def do_get_server(self, data):
        return {"config": self._inst(data).cfg}

    def do_save_server(self, data):
        inst = self._inst(data) if data.get("id") else None
        new = self._check_server(data.get("config") or {}, inst, bool(data.get("confirmed")))
        if inst:
            changed = any(inst.cfg.get(k) != v for k, v in new.items()
                          if k not in ("name", "autostart", "auto_restart"))
            inst.cfg.update(new)
        else:
            changed = False
            srv = dict(SERVER_DEFAULTS, **new)
            srv["id"] = self.new_id(srv["name"])
            self.cfg["servers"].append(srv)
            inst = self.instances[srv["id"]] = Instance(srv)
        self.save()
        busy = self.task and self.task.state == "running"
        if not inst.alive and not busy:              # otherwise it downloads when it is next started
            self.ensure_installed(inst.cfg)
        return {"id": inst.id, "restart": changed and inst.alive}

    def _check_server(self, c, inst, confirmed):
        """Check the Add / Edit form. Returns the settings to save."""
        def text(key):
            v = c.get(key, "")
            if not isinstance(v, str) or len(v) > 1000 or "\0" in v:
                raise Problem("The form has a value Gamehost can't use.")
            return v.strip()

        def number(key, label, lo, hi):
            try:
                n = int(c.get(key))
            except (TypeError, ValueError):
                n = None
            if n is None or not lo <= n <= hi:
                raise Problem(f"{label} must be a whole number from {lo} to {hi}.")
            return n

        old = inst.cfg if inst else {}
        others = [s for s in self.cfg["servers"] if s is not old]
        name = text("name")
        if not name or len(name) > 80:
            raise Problem("Give the server a name of up to 80 characters.")
        if any(s["name"].lower() == name.lower() for s in others):
            raise Problem(f"There is already a server called “{name}”.")

        port = number("port", "The port", 1, 65535)
        if self.ports and port not in self.ports:
            raise Problem(f"Port {port} isn't one of the ports this Gamehost publishes "
                          f"({os.environ.get('GAMEHOST_PORTS', '')})."
                          + (" You can change them in Settings, under Docker container." if self.container else ""))
        if port == self.panel_port:
            raise Problem(f"Port {port} is used by this panel. Pick another port.")
        # behind published ports, a server that only listens on 127.0.0.1 can't be reached at all
        host = "0.0.0.0" if self.ports else old.get("host", "0.0.0.0")
        clash = self.port_conflict(port, host, exclude=old.get("id"))
        if clash:
            raise Problem(f"Port {port} is already used by “{clash['name']}”. Pick another port.")

        data_dir = self._folder(text("data_dir"), old.get("data_dir"), "data folder") \
            or self.default_data_dir(name)
        same = os.path.normcase(os.path.realpath(data_dir))
        for s in others:
            if os.path.normcase(os.path.realpath(s["data_dir"])) == same:
                raise Problem(f"“{s['name']}” already uses that data folder. Two servers sharing one league "
                              "would overwrite each other's saves.")

        version, gdir = text("version"), ""
        if version == "custom":
            gdir = self._folder(text("gamecast_dir"), old.get("gamecast_dir"), "Gamecast folder")
            if not gdir or not self.gamecast_ok(gdir):
                raise Problem("There is no Gamecast server.js in that Gamecast folder.")
            version = gamecast_label(gdir)
        elif version not in VERSIONS:
            raise Problem("Pick a Gamecast version.")
        if inst and not confirmed and os.path.isfile(os.path.join(data_dir, "league.json")):
            was = self.server_version(old)[0]
            if was != version:
                raise NeedsConfirm(
                    f"This league was played on Gamecast {was}. Gamecast upgrades a v1 save when 2.0 starts, and "
                    "older versions can't read newer saves, so this can't be undone without a backup of the "
                    "data folder.\n\nSwitch anyway?")
        return {
            "name": name, "port": port, "host": host, "password": text("password"),
            "data_dir": data_dir, "version": version, "gamecast_dir": gdir,
            "api_rate": number("api_rate", "API rate limit", 0, 100000),
            "video_max_mb": number("video_max_mb", "Video storage", 0, 1000000),
            "extra_args": text("extra_args"),
            "auto_restart": bool(c.get("auto_restart")), "autostart": bool(c.get("autostart")),
        }

    @staticmethod
    def _folder(value, old, what):
        """A folder typed into the panel. New ones must be inside STATE_DIR, the part that is kept."""
        if not value or value == old:
            return value
        path = os.path.normpath(os.path.join(STATE_DIR, value))
        if not inside_state_dir(path):
            raise Problem(f"The {what} must be inside {STATE_DIR}.")
        return path

    def do_remove_server(self, data):
        inst = self._inst(data)
        if inst.alive or inst.restart_job:
            raise Problem("Stop the server before removing it.")
        self.cfg["servers"] = [s for s in self.cfg["servers"] if s["id"] != inst.id]
        del self.instances[inst.id]
        self.save()

    def do_get_settings(self, data):
        st = self.cfg["settings"]
        return {"source": self.source(), "stop_timeout": st["stop_timeout"],
                "sources": {k: v["label"] for k, v in SOURCES.items()},
                "container": self.container and self.container.env}

    def do_save_settings(self, data):
        try:
            timeout = int(data.get("stop_timeout"))
        except (TypeError, ValueError):
            timeout = 0
        if not 2 <= timeout <= 300:
            raise Problem("Stop timeout must be from 2 to 300 seconds.")
        grace = self.container and self.container.form()["stop_grace"]
        if grace and timeout != self.cfg["settings"]["stop_timeout"] and timeout > grace - 5:
            raise Problem(f"Docker gives Gamehost {grace} seconds to shut down, so the stop timeout can be at most "
                          f"{grace - 5}. Raise “Time to shut down” under Docker container first.")
        if data.get("source") not in SOURCES:
            raise Problem("Pick where to download Gamecast from.")
        self.cfg["settings"].update(stop_timeout=timeout, source=data["source"])
        self.save()

    def do_get_container(self, data):
        if not self.container:
            raise Problem("Gamehost isn't running from compose.yaml.")
        return {"config": self.container.form(), "zones": sorted(zoneinfo.available_timezones())}

    def do_save_container(self, data):
        box = self.container
        if not box:
            raise Problem("Gamehost isn't running from compose.yaml.")
        config = data.get("config")
        if not isinstance(config, dict):
            raise Problem("The form has a value Gamehost can't use.")
        new = box.check(config, self.cfg["settings"]["stop_timeout"])
        if all(box.env.get(k) == v for k, v in new.items()):
            return {"unchanged": True}
        servers = self.cfg["servers"]
        moves = move_ports(servers, parse_ports(new["LEAGUE_PORTS"]), self.panel_port)
        if moves is None:
            raise Problem(f"You have {len(servers)} servers. Allow at least that many league ports.")
        last = box.last()
        if last and last["state"] == "applying":
            raise Problem("Gamehost is already applying container settings. Give it a minute.")
        if not box.helper_ready():
            lines = "\n".join(f"{k}='{v}'" for k, v in new.items() if k != "GAMEHOST_PASSWORD")
            raise Problem("The helper container isn't running, so Gamehost can't restart itself. Start it with "
                          "“docker compose up -d”, or put this in the .env file next to compose.yaml and run "
                          f"that command:\n\n{lines}")
        if self.task and self.task.state == "running":
            raise Problem("Wait for the Gamecast download to finish first.")
        if not data.get("confirmed"):
            text = "Gamehost saves and stops every league, then restarts with these settings. You'll need to " \
                   "sign in again."
            if moves:
                text += "\n\nThese servers move to a new port:\n" + "\n".join(
                    f"{s['name']}: {s['port']} → {moves[s['id']]}" for s in servers if s["id"] in moves)
            idle = [i.cfg["name"] for i in self.instances.values() if i.alive and not i.cfg.get("autostart")]
            if idle:
                text += "\n\nThese don't start with Gamehost, so start them again afterwards: " + ", ".join(idle)
            if new["PANEL_BIND"] not in ("", "0.0.0.0:", box.env["PANEL_BIND"]):
                text += f"\n\nThe panel will only answer at {new['PANEL_BIND'][:-1]}. Make sure you can reach " \
                        "that, or you'll have to change PANEL_BIND in .env to get back in."
            raise NeedsConfirm(text)
        print("Container settings changed in the panel; restarting.", flush=True)
        return {"id": box.send(new), "panel_port": new["PANEL_PORT"], "old_port": box.env["PANEL_PORT"]}


# ---------------------------------------------------------------- signing in

class Auth:
    """One password, sessions in memory (restarting Gamehost signs everyone out)."""

    def __init__(self, password):
        self._hash = self._digest(password)
        self._sessions = {}
        self._failures = {}
        self._lock = threading.Lock()

    @staticmethod
    def _digest(text):
        return hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest()

    def login(self, password, ip):
        """A new session token, or None if the password is wrong."""
        now = time.time()
        with self._lock:
            self._failures = {k: [t for t in v if now - t < LOGIN_WINDOW] for k, v in self._failures.items()
                              if now - v[-1] < LOGIN_WINDOW}
            tries = self._failures.get(ip, [])
            if len(tries) >= LOGIN_TRIES:
                raise Problem("Too many wrong passwords. Wait a minute and try again.")
            if not isinstance(password, str) or not hmac.compare_digest(self._digest(password), self._hash):
                self._failures[ip] = tries + [now]
                return None
            self._sessions = {k: t for k, t in self._sessions.items() if t > now}
            token = secrets.token_urlsafe(32)
            self._sessions[token] = now + SESSION_DAYS * 86400
            return token

    def valid(self, token):
        with self._lock:
            return self._sessions.get(token, 0) > time.time()

    def logout(self, token):
        with self._lock:
            self._sessions.pop(token, None)


def panel_password():
    """The panel's password, and whether it was made up here."""
    given = os.environ.get("GAMEHOST_PASSWORD", "")
    if given:
        return given, False
    try:
        with open(PASSWORD_FILE, encoding="utf-8") as f:
            saved = f.read().strip()
        if saved:
            return saved, True
    except FileNotFoundError:
        pass
    password = secrets.token_urlsafe(12)
    fd = os.open(PASSWORD_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(password + "\n")
    return password, True


# ---------------------------------------------------------------- HTTP

TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".ttf": "font/ttf"}


def static_files():
    """URL path -> file. A fixed list, so no request can reach any other file."""
    files = {"/": os.path.join(WEB_DIR, "index.html"), "/IFL.svg": os.path.join(APP_DIR, "assets", "IFL.svg")}
    for name in ("app.js", "style.css"):
        files["/" + name] = os.path.join(WEB_DIR, name)
    for name in ("BarlowCondensed-ExtraBold.ttf", "Inter-Regular.ttf", "Inter-ExtraBold.ttf"):
        files["/fonts/" + name] = os.path.join(APP_DIR, "assets", "fonts", name)
    return files


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "IFL-Gamehost"
    sys_version = ""
    timeout = 30
    manager = auth = None
    files = {}

    def log_message(self, *args):
        pass

    def reply(self, status, body, ctype="application/json", headers=()):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                                                    "base-uri 'none'; form-action 'self'")
        for k, v in headers or [("Cache-Control", "no-store")]:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def token(self):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE:
                return v
        return ""

    def cookie(self, value, age):
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "").lower() == "https" else ""
        return ("Set-Cookie", f"{COOKIE}={value}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict{secure}")

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path in self.files:
            path = self.files[url.path]
            with open(path, "rb") as f:
                body = f.read()
            ext = posixpath.splitext(path)[1]
            cache = "max-age=86400" if ext == ".ttf" else "no-cache"
            return self.reply(200, body, TYPES[ext], [("Cache-Control", cache)])
        if url.path == "/healthz":
            return self.answer(lambda: self.manager.ask(lambda: {"ok": True}))
        if url.path == "/api/state":
            if not self.auth.valid(self.token()):
                return self.reply(401, {"error": "Sign in first."})
            q = dict(urllib.parse.parse_qsl(url.query))
            after = int(q["after"]) if q.get("after", "").isdecimal() else 0
            return self.answer(lambda: self.manager.ask(self.manager.state, q.get("server"), after, q.get("boot")))
        self.reply(404, {"error": "Not found."})

    do_HEAD = do_GET

    def do_POST(self):
        # The custom header can't be sent from another site (nor from a league on another port of this
        # host) without a CORS preflight, which is never granted.
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal() or int(length) > MAX_BODY or self.headers.get("X-Gamehost") != "1":
            self.close_connection = True             # the body is left unread
            return self.reply(400, {"error": "Bad request."})
        try:
            data = json.loads(self.rfile.read(int(length)) or b"{}")
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            return self.reply(400, {"error": "Bad request."})
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/login":
            return self.answer(lambda: self.login(data))
        if not self.auth.valid(self.token()):
            return self.reply(401, {"error": "Sign in first."})
        if path == "/api/logout":
            self.auth.logout(self.token())
            return self.reply(200, {}, headers=[self.cookie("", 0)])
        if path.startswith("/api/do/"):
            return self.answer(lambda: self.manager.ask(self.manager.action, path[len("/api/do/"):], data))
        self.reply(404, {"error": "Not found."})

    def login(self, data):
        token = self.auth.login(data.get("password"), self.client_address[0])
        if not token:
            raise Problem("That password isn't right.")
        self.reply(200, {}, headers=[self.cookie(token, SESSION_DAYS * 86400)])

    def answer(self, fn):
        try:
            result = fn()
        except NeedsConfirm as e:
            return self.reply(409, {"confirm": str(e)})
        except Problem as e:
            return self.reply(400, {"error": str(e)})
        except ConnectionError:
            raise
        except Exception as e:
            traceback.print_exc()
            return self.reply(500, {"error": f"Something went wrong: {e}"})
        if result is not None:
            self.reply(200, result)


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


def main():
    sys.stdout.reconfigure(errors="replace")     # a server name must never break a message
    host = os.environ.get("GAMEHOST_HOST") or "127.0.0.1"
    try:
        port = int(os.environ.get("GAMEHOST_PORT") or 8080)
        ports = parse_ports(os.environ.get("GAMEHOST_PORTS"))
    except ValueError as e:
        raise SystemExit(f"GAMEHOST_PORT or GAMEHOST_PORTS isn't valid: {e}")
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        password, made_up = panel_password()
        manager = WebManager(ports, port)
    except PermissionError as e:
        raise SystemExit(f"Gamehost can't write to its data folder: {e}\n"
                         "If it is a folder you mounted into Docker, give it to user 1000 "
                         "(sudo chown -R 1000:1000 <folder>).")

    Handler.manager, Handler.auth, Handler.files = manager, Auth(password), static_files()
    server = Server((host, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def request_stop(*_):
        manager.stop_requested = True       # only a flag: a signal can arrive while the queue is locked
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    print(f"{APP_NAME} {APP_VERSION} web panel on http://{'localhost' if host in ('0.0.0.0', '') else host}:{port}")
    if made_up:
        print(f"Panel password: {password}\n  (saved in {PASSWORD_FILE}; set GAMEHOST_PASSWORD to choose your own)")
    sys.stdout.flush()
    manager.run()
    server.shutdown()
    print("Gamehost stopped.", flush=True)


if __name__ == "__main__":
    main()
