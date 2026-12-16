#!/usr/bin/env python3
"""Web panel. Python standard library only, so there is nothing that can go out of date."""
import http.cookies
import http.server
import json
import mimetypes
import re
import secrets
import socket
import socketserver
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))
sys.dont_write_bytecode = True

from surfkit import backup, issues, maps, ops, records, selfupdate, server  # noqa: E402
from surfkit.config import Config  # noqa: E402
from surfkit.rcon import RconError  # noqa: E402
from surfkit.util import SurfError  # noqa: E402

STATIC = APP / "panel/static"
SESSION_HOURS = 24 * 14


class Poller(threading.Thread):
    """Keeps one fresh picture of the server, however many browser tabs are open."""

    def __init__(self):
        super().__init__(daemon=True)
        self.data = {"ready": False}
        self.wake = threading.Event()
        self.seen = 0.0     # when somebody last looked at the panel

    def run(self):
        while True:
            try:
                self.data = self.look()
                server.trim_console(Config.load())
            except Exception:  # noqa: BLE001 - the panel has to stay up when anything else is broken
                traceback.print_exc()
                self.data = {**self.data, "ready": True, "panel_error": "The panel could not read the server state, see: journalctl -u css-surf-panel"}
            self.wake.wait(4 if time.time() - self.seen < 20 else 60)
            self.wake.clear()

    @staticmethod
    def look():
        cfg = Config.load()
        service = server.service_state()
        st = None
        if service.get("ActiveState") in ("active", "activating"):
            try:
                st = server.status(cfg)
                saved = set(ops.admins(cfg))
                for p in st["players"]:
                    p["admin"] = p["admin"] or p["steamid"] in saved
            except RconError:
                pass
        retry_postponed_update(cfg, st)
        return {"ready": True, "at": time.time(), "service": service.get("ActiveState", "unknown"), "server": st,
                "hostname": cfg["HOSTNAME"], "join_password": cfg["JOIN_PASSWORD"], "lan": lan_address(cfg), "issues": issues.collect(cfg, st, service)}


def update_on_start(cfg):
    """Every time the panel starts: install the newest version of this program if GitHub has one."""
    if cfg["AUTO_UPDATE"] != "1":
        return
    if time.time() - (selfupdate.last().get("at") or 0) < selfupdate.SOON:
        return      # just checked, or the panel was restarted by that very update
    try:
        selfupdate.start(cfg)
    except (SurfError, OSError, subprocess.SubprocessError) as e:
        print(f"update check: {e}", flush=True)


def retry_postponed_update(cfg, st):
    """An update that waited for players goes in once the server is empty."""
    done = selfupdate.last()
    if (cfg["AUTO_UPDATE"] == "1" and done.get("state") == "postponed" and st is not None and not st["players"]
            and time.time() - (done.get("at") or 0) > selfupdate.SOON and not selfupdate.busy()):
        try:
            selfupdate.start(cfg)
        except (SurfError, OSError, subprocess.SubprocessError) as e:
            print(f"update check: {e}", flush=True)


def lan_address(cfg):
    """This machine's own address, for joining from inside the home network. Sends nothing."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            return f"{s.getsockname()[0]}:{cfg.port}"
    except OSError:
        return None


class Jobs:
    """One long job (update, map download, restore) at a time, with its output kept for the page."""

    def __init__(self):
        self.lock = threading.Lock()
        self.current = None

    def start(self, title, args):
        with self.lock:
            if self.current and self.current["running"]:
                raise SurfError(f"still busy with: {self.current['title']}")
            job = self.current = {"id": secrets.token_hex(4), "title": title, "running": True, "ok": None, "log": []}
        threading.Thread(target=self._run, args=(job, args), daemon=True).start()
        return job

    @staticmethod
    def _run(job, args):
        try:
            p = subprocess.Popen([sys.executable, str(APP / "surfctl"), *args], stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, errors="replace")
            for line in p.stdout:
                job["log"] = (job["log"] + [line.rstrip()])[-300:]
            job["ok"] = p.wait() == 0
        except OSError as e:
            job["log"].append(str(e))
            job["ok"] = False
        job["running"] = False
        poller.wake.set()


class Sessions:
    def __init__(self):
        self.tokens, self.fails, self.lock = {}, {}, threading.Lock()

    def login(self, ip, password):
        now = time.time()
        with self.lock:
            recent = [t for t in self.fails.get(ip, []) if now - t < 300]
            if len(recent) >= 5:
                raise SurfError("Too many wrong passwords. Wait five minutes.")
            self.fails[ip] = recent + [now]      # counted first, so parallel guesses do not slip through
        stored = Config.load()["PANEL_PASSWORD_HASH"]
        if not stored or not ops.check_password(password, stored):
            return None
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.fails.pop(ip, None)
            self.tokens = {t: v for t, v in self.tokens.items() if v[0] > now}
            self.tokens[token] = (now + SESSION_HOURS * 3600, stored)
        return token

    def valid(self, token):
        expires, stored = self.tokens.get(token, (0, None))
        # changing the password signs everyone out
        return expires > time.time() and stored == Config.load()["PANEL_PASSWORD_HASH"]


poller, jobs, sessions = Poller(), Jobs(), Sessions()


# ------------------------------------------------------------------------------ API

def text(body, key, pattern, limit=200):
    value = body.get(key)
    if not isinstance(value, str) or len(value) > limit or not re.fullmatch(pattern, value):
        raise SurfError(f"invalid {key}")
    return value


MAP = r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,62}"


def get_state(cfg, q):
    idle = time.time() - poller.seen > 15      # nobody was looking, so the data may be a minute old
    poller.seen = time.time()
    if idle:
        poller.wake.set()
    return {**poller.data, "job": jobs.current}


def get_maps(cfg, q):
    try:
        remote, error = maps.fastdl_maps(cfg, refresh="refresh" in q), None
    except SurfError as e:
        remote, error = {}, str(e)
    zones, here = maps.zone_info(cfg), maps.installed(cfg)
    rows = [{"name": m, "installed": True, "fastdl": m in remote, **zones.get(m.lower(), {"zoned": False, "stages": 0, "bonuses": 0, "tier": None})}
            for m in here]
    rows += [{"name": m, "installed": False, "fastdl": True, "size": remote[m], **zones.get(m.lower(), {"zoned": False, "stages": 0, "bonuses": 0, "tier": None})}
             for m in remote if m not in here]
    return {"maps": sorted(rows, key=lambda r: r["name"].lower()), "error": error, "source": f"{cfg['FASTDL_REPO']} on GitHub" if cfg["FASTDL_REPO"] else cfg["FASTDL_URL"]}


def get_records(cfg, q):
    name = q.get("map", [""])[0]
    if name and not re.fullmatch(MAP, name):
        raise SurfError("invalid map")
    return {"map": name, "boards": records.for_map(cfg, name) if name else [], "recent": records.recent(cfg)}


def get_console(cfg, q):
    """New console output since `after`. The file starts over when the server restarts."""
    try:
        after = int(q.get("after", ["-1"])[0])
    except ValueError:
        after = -1
    shown, position, reset = server.console_since(cfg, after)
    return {"text": shown, "next": position, "reset": reset}


def get_backups(cfg, q):
    program = selfupdate.summary(cfg)
    return {"backups": backup.listing(cfg), "versions": {"This program": (program["commit"] or "")[:7] or None, "CS:S": server.local_version(cfg), **_installed(cfg)},
            "admins": ops.admins(cfg), "program": program}


def _installed(cfg):
    try:
        return json.loads((cfg.state / "installed.json").read_text())
    except (OSError, ValueError):
        return {}


def post_map(cfg, b):
    name = text(b, "map", MAP)
    if name not in maps.installed(cfg):
        raise SurfError(f"{name} is not installed")
    return jobs.start(f"Switching to {name}", ["map", name])


def post_server(cfg, b):
    action = text(b, "action", "start|stop|restart")
    return jobs.start({"start": "Starting", "stop": "Stopping", "restart": "Restarting"}[action] + " the server", [action])


def post_install(cfg, b):
    if b.get("all") is True:
        return jobs.start("Installing new maps", ["sync-maps"])
    name = text(b, "map", MAP)
    return jobs.start(f"Installing {name}", ["install-map", name])


def post_command(cfg, b):
    command = text(b, "command", r"[^\r\n\0]+", 400).strip()
    return {"output": server.rcon(cfg, command)}


def post_kick(cfg, b):
    if not isinstance(b.get("userid"), int):
        raise SurfError("invalid userid")
    server.rcon(cfg, f"kickid {b['userid']} Kicked by an admin")
    poller.wake.set()
    return {}


def post_admin(cfg, b):
    sid = ops.set_admin(cfg, text(b, "steamid", r"[^\r\n\"]{5,100}"), b.get("on") is True, str(b.get("name", "")))
    poller.wake.set()
    return {"steamid": sid}


def post_dismiss(cfg, b):
    issues.dismiss(cfg, text(b, "id", r"[0-9a-f]{12}"))
    poller.wake.set()
    return {}


def post_backup(cfg, b):
    return jobs.start("Making a backup", ["backup"])


def post_restore(cfg, b):
    name = text(b, "name", r"(data|mods)-[\w\-]+\.tar\.gz")
    return jobs.start(f"Restoring {name}", ["restore", name])


def post_selfupdate(cfg, b):
    if selfupdate.busy():
        raise SurfError("already checking or updating")
    selfupdate.start(cfg)
    return {}


def post_update(cfg, b):
    return jobs.start("Updating CS:S and the mods", ["update"])


GET = {"state": get_state, "maps": get_maps, "records": get_records, "console": get_console, "backups": get_backups}
POST = {"map": post_map, "server": post_server, "install": post_install, "command": post_command, "kick": post_kick,
        "admin": post_admin, "dismiss": post_dismiss, "backup": post_backup, "restore": post_restore, "update": post_update,
        "selfupdate": post_selfupdate}


# ----------------------------------------------------------------------------- HTTP

class Handler(http.server.BaseHTTPRequestHandler):
    server_version, sys_version = "css-surf", ""
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, fmt, *args):
        pass

    def reply(self, code, body, kind="application/json", headers=()):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def token(self):
        try:
            jar = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        except http.cookies.CookieError:
            return ""
        return jar["surf"].value if "surf" in jar else ""

    def call(self, fn, arg):
        try:
            result = fn(Config.load(), arg)
            self.reply(200, result if result is not None else {})
        except (SurfError, RconError) as e:
            self.reply(400, {"error": str(e)})
        except BrokenPipeError:
            pass
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            self.reply(500, {"error": "Something went wrong in the panel, see: journalctl -u css-surf-panel"})

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path.startswith("/api/"):
            if not sessions.valid(self.token()):
                return self.reply(401, {"error": "sign in"})
            fn = GET.get(url.path[5:])
            return self.call(fn, parse_qs(url.query)) if fn else self.reply(404, {"error": "not found"})
        name = "index.html" if url.path == "/" else url.path.lstrip("/")
        if not re.fullmatch(r"[a-z]+\.(html|js|css|svg)", name) or not (STATIC / name).is_file():
            return self.reply(404, b"not found", "text/plain")
        self.reply(200, (STATIC / name).read_bytes(), (mimetypes.guess_type(name)[0] or "text/plain") + "; charset=utf-8")

    do_HEAD = do_GET

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = -1
        if not 0 <= size <= 65536:
            self.close_connection = True
            return self.reply(413, {"error": "too large"})
        raw = self.rfile.read(size)
        # Other websites cannot send this header or content type without permission we never give.
        if self.headers.get("X-Surf") != "1" or not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.reply(403, {"error": "refused"})
        try:
            body = json.loads(raw or b"{}")
            assert isinstance(body, dict)
        except (ValueError, AssertionError):
            return self.reply(400, {"error": "bad request"})
        path = urlsplit(self.path).path
        if path == "/api/login":
            try:
                token = sessions.login(self.client_address[0], str(body.get("password", ""))[:200])
            except SurfError as e:
                return self.reply(429, {"error": str(e)})
            if not token:
                return self.reply(401, {"error": "Wrong password"})
            return self.reply(200, {}, headers=[("Set-Cookie", f"surf={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_HOURS * 3600}")])
        if not sessions.valid(self.token()):
            return self.reply(401, {"error": "sign in"})
        if path == "/api/logout":
            sessions.tokens.pop(self.token(), None)
            return self.reply(200, {}, headers=[("Set-Cookie", "surf=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0")])
        fn = POST.get(path[5:]) if path.startswith("/api/") else None
        return self.call(fn, body) if fn else self.reply(404, {"error": "not found"})


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # The stock version looks up this machine's name in DNS first, which can hang for many seconds.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


if __name__ == "__main__":
    cfg = Config.load()
    if not cfg["PANEL_PASSWORD_HASH"]:
        sys.exit("No panel password yet. Set one with: sudo surfctl panel-password")
    issues.BACKGROUND = True
    poller.start()
    threading.Thread(target=update_on_start, args=(cfg,), daemon=True).start()
    print(f"Panel on http://{cfg['PANEL_BIND']}:{cfg['PANEL_PORT']}", flush=True)
    Server((cfg["PANEL_BIND"], int(cfg["PANEL_PORT"])), Handler).serve_forever()
