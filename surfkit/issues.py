"""Finds problems and says what they mean.

Two sources: logs (what went wrong) and live checks (what is wrong now).
Every problem has a stable id, so it can be dismissed and only comes back if it happens again."""
import hashlib
import json
import re
import shutil
import threading
import time
import urllib.error
from datetime import datetime
from urllib.parse import quote

from . import maps, selfupdate, server
from .rcon import RconError
from .util import SurfError, open_url, write_atomic

CRITICAL, WARNING, INFO = "critical", "warning", "info"
DAYS = 3
SILENT = 60         # seconds without an answer that are normal while the server starts
ZONES_LOAD = 20     # seconds after a map start in which the timer may still be loading zones

# Harmless lines that would only hide real problems.
NOISE = [re.compile(p) for p in (
    r"DeprecateExactTimeInt query failed",      # timer, once on a brand new database
    r"^SourceMod error session started", r"^Info \(map", r"^Error log file session closed",
)]

# What common errors mean and what to do about them.
HINTS = [(re.compile(p, re.I), h) for p, h in (
    (r"gamedata|signature|Failed to (get|find|load).*(address|offset|conf)|could not (find|locate)",
     "Usually a CS:S update moved things around inside the game. Run Update; if it stays, SourceMod or the timer needs a newer version (versions.json)."),
    (r"no such (column|table)|syntax error|SQL|database", "The timer had trouble with its database. Make a backup, then restart the server."),
    (r"database is locked", "Something else is writing to the timer database. Close other programs that have it open."),
    (r"Native .* not found|required extension|unable to load extension", "A plugin needs something that is not loaded. Run Update to reinstall the mods."),
    (r"Zone|zone", "The timer zones for this map may be wrong. Check them in game with !zones as an admin."),
    (r"Invalid convar|unknown command", "A setting in custom.cfg may be misspelled."),
)]

CONSOLE = [(re.compile(p), sev, title, hint) for p, sev, title, hint in (
    (r"Unable to load plugin \"(?!addons/metamod/bin/linux64)(.+?)\"", CRITICAL, "Metamod did not load", "Run Update to reinstall the mods."),
    (r"(Host_Error: .+)", CRITICAL, "The game stopped the map with an error", "If it names a map file, that map is probably broken. Switch to another map."),
    (r"(ED_Alloc: no free edicts)", CRITICAL, "The map ran out of entities", "The map creates more objects than CS:S allows and the server will crash. Switch map."),
    (r"(CreateEvent:? .*failed|Couldn't bind.*|WARNING: UDP_OpenSocket: .*bind.*)", CRITICAL, "The server port is in use", "Another server may be running on the same port."),
    (r"(Map .* missing|CModelLoader::Map_IsValid: .*|.*(?:map|Map) load failed.*)", WARNING, "A map could not be loaded", "The map file may be damaged. Delete it and install it again."),
    (r"(MasterRequestRestart|Your server (?:needs to be restarted|is out of date).*)", WARNING, "Steam wants this server updated", "Run Update."),
)]


def _id(*parts):
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:12]


def _issue(severity, title, detail, hint="", key=None, count=1, first=None, last=None, where="", live=False):
    now = time.time()
    return {"id": _id(*(key or (title, detail))), "severity": severity, "title": title, "detail": detail, "hint": hint,
            "count": count, "first": first or now, "last": last or now, "where": where, "live": live}


def _hint(text):
    return next((h for p, h in HINTS if p.search(text)), "")


# ---------------------------------------------------------------------------- logs

SM_LINE = re.compile(r"^L (\d\d/\d\d/\d{4} - \d\d:\d\d:\d\d): (.*)$")


def sourcemod_errors(text):
    """Group SourceMod error-log lines: same plugin and same message (numbers aside) is one problem."""
    groups, current = {}, None
    for line in text.splitlines():
        m = SM_LINE.match(line)
        if not m:
            continue
        msg = m.group(2).strip()
        try:
            at = datetime.strptime(m.group(1), "%m/%d/%Y - %H:%M:%S").timestamp()
        except ValueError:
            continue
        if any(p.search(msg) for p in NOISE):
            current = None
            continue
        exc = re.match(r"\[SM\] Exception reported: (.*)", msg)
        if exc:
            current = {"msg": exc.group(1), "plugin": "", "stack": [], "at": at}
            groups.setdefault("pending", []).append(current)
            continue
        if msg.startswith("[SM]") and current is not None:
            blame = re.match(r"\[SM\] (?:Blaming|Plugin)[^:]*: (.+)", msg)
            if blame:
                current["plugin"] = blame.group(1)
            elif re.match(r"\[SM\]\s+\[\d+\]", msg):
                current["stack"].append(msg[4:].strip())
            continue
        current = None
        own = re.match(r"\[([^\]]+\.smx)\] (.*)", msg)
        groups.setdefault("pending", []).append(
            {"msg": own.group(2) if own else msg, "plugin": own.group(1) if own else "", "stack": [], "at": at})

    out = {}
    for e in groups.get("pending", []):
        key = ("sm", e["plugin"], re.sub(r"\d+", "#", e["msg"]))
        if key in out:
            i = out[key]
            i["count"] += 1
            i["last"] = max(i["last"], e["at"])
            i["detail"] = e["msg"]
        else:
            plugin = e["plugin"] or "SourceMod"
            out[key] = _issue(WARNING, f"{plugin} reported an error", e["msg"], _hint(e["msg"]), key, 1, e["at"], e["at"],
                              "\n".join(e["stack"][:6]))
    return list(out.values())


def from_logs(cfg):
    issues, cutoff = [], time.time() - DAYS * 86400
    text = ""
    for f in sorted((cfg.sm / "logs").glob("errors_*.log")) if (cfg.sm / "logs").exists() else []:
        if f.stat().st_mtime >= cutoff:
            with open(f, "rb") as fh:
                fh.seek(max(0, f.stat().st_size - 2_000_000))
                text += fh.read().decode("utf-8", "replace") + "\n"
    issues += [i for i in sourcemod_errors(text) if i["last"] >= cutoff]

    if cfg.console.exists():
        size, at = cfg.console.stat().st_size, cfg.console.stat().st_mtime
        with open(cfg.console, "rb") as fh:
            fh.seek(max(0, size - 2_000_000))
            lines = fh.read().decode("utf-8", "replace").splitlines()
        found = {}
        for line in lines:
            if line.startswith("rcon from"):
                continue
            for pattern, sev, title, hint in CONSOLE:
                m = pattern.search(line)
                if m:
                    key = ("console", title, re.sub(r"\d+", "#", m.group(1)))
                    if key in found:
                        found[key]["count"] += 1
                    else:
                        found[key] = _issue(sev, title, m.group(1), hint, key, 1, at, at)
                    break
        issues += found.values()

    crashes, fallbacks, zone_errors = [], [], []
    for e in server.events(cfg, cutoff):
        {"crash": crashes, "fallback": fallbacks, "zones-failed": zone_errors}.get(e["kind"], []).append(e)
    by_map = {}
    for c in crashes:
        by_map.setdefault(c.get("map") or "unknown map", []).append(c)
    for name, group in by_map.items():
        last = group[-1]
        issues.append(_issue(CRITICAL, f"The server crashed on {name}", f"Exit: {last.get('code')} {last.get('status')}. It restarted by itself.",
                             "If it is always the same map, the map is the likely cause. If it started after a CS:S update, run Update.",
                             ("crash", name), len(group), group[0]["at"], last["at"], "\n".join(last.get("tail", [])[-12:])))
    for e in fallbacks[-1:]:
        issues.append(_issue(CRITICAL, f"{e['map']} kept crashing the server", "Started on the default map instead.", "Avoid this map or reinstall it.",
                             ("fallback", e["map"]), len(fallbacks), fallbacks[0]["at"], e["at"]))
    for e in zone_errors[-1:]:
        issues.append(_issue(WARNING, "Bundled timer zones could not be added at start", e.get("error", ""),
                             "New maps may have no zones. Run Update, or draw them in game with !zones.",
                             ("zones-failed",), len(zone_errors), zone_errors[0]["at"], e["at"]))
    return issues


# --------------------------------------------------------------------- live checks

_last_answer = 0.0
_slow = {}
_busy = set()
BACKGROUND = False      # the panel turns this on, so an unreachable GitHub or Steam cannot hold up the dashboard


def _cached(key, seconds, fn):
    """Network checks run at most every few minutes, and never break the panel.
    None = no answer yet, an exception = the check itself failed."""
    def check():
        try:
            value = fn()
        except Exception as e:  # noqa: BLE001 - an offline check must not hide the others
            value = e
        _slow[key] = (time.time(), value)
        _busy.discard(key)

    if time.time() - _slow.get(key, (0, None))[0] > seconds and key not in _busy:
        _busy.add(key)
        if BACKGROUND:
            threading.Thread(target=check, daemon=True).start()
        else:
            check()
    return _slow.get(key, (0, None))[1]


def _reachable(url):
    try:
        with open_url(url, 10, "HEAD") as r:
            return r.status == 200
    except urllib.error.HTTPError:
        return False


def live(cfg, st, service):
    """st is server.status() or None, service is systemctl's view."""
    global _last_answer
    out = []

    def add(sev, title, detail, hint="", key=None, where=""):
        out.append(_issue(sev, title, detail, hint, ("live",) + tuple(key or (title,)), where=where, live=True))

    if st is None:
        state = service.get("ActiveState")
        if state in ("active", "activating"):
            started = int(service.get("ActiveEnterTimestampMonotonic") or 0) / 1e6
            if time.monotonic() - max(started, _last_answer) > SILENT:
                add(CRITICAL, "The server is not answering", "The process runs, but has not responded for over a minute.", "Press Restart.")
        elif state != "deactivating":
            add(CRITICAL, "The server is stopped", f"Service state: {service.get('ActiveState', 'unknown')}.", "Press Start.")
    else:
        _last_answer = time.monotonic()
        name = st["map"]
        if not st["plugin"]:
            add(CRITICAL, "The surf plugins are not running", "The game is up, but without timer, records or endless maps.",
                "Usually follows a CS:S update. Run Update; if it stays, newer SourceMod or timer versions are needed (versions.json).")
        else:
            if st.get("broken"):
                add(CRITICAL, "Some plugins failed to load", st["broken"], "Run Update to reinstall the mods.", ("plugins", st["broken"]))
            if not st.get("timer"):
                add(CRITICAL, "The timer is not running", "No times or records are being saved.", "Press Restart. If it stays, run Update.")
            elif not (st.get("start") and st.get("end")) and st.get("uptime", 0) > ZONES_LOAD:
                add(WARNING, f"{name} has no timer zones", "The timer cannot start or finish here, so no records are saved.",
                    "Join as admin and type !zones to draw a start and an end zone.", ("nozones", name))
            if st.get("timelimit") not in (0, None):
                add(WARNING, "A time limit is active", f"mp_timelimit is {st['timelimit']}.", "Remove mp_timelimit from cfg/surf/custom.cfg.")
        if name:
            remote = _cached("fastdl", 90, lambda: maps.fastdl_maps(cfg))   # itself cached for five minutes
            if isinstance(remote, Exception):
                add(INFO, "Could not check the FastDL repo", str(remote))
                remote = None
            if remote is not None and name not in remote:
                other = next((r for r in remote if r.lower() == name.lower()), None)
                if other:
                    add(WARNING, "Map name differs from FastDL", f"The server runs {name}, FastDL has {other}. Upper and lower case matter there, so players cannot download it.",
                        f"Switch to {other} from the Maps list.", ("case", name))
                else:
                    add(WARNING, f"{name} is not on FastDL", "Players who do not have this map cannot download it.",
                        f"Add cstrike/maps/{name}.bsp.bz2 to {cfg['FASTDL_REPO']}." if cfg["FASTDL_REPO"] else
                        f"Upload maps/{name}.bsp.bz2 to your FastDL, then update {maps.INDEX} with surfctl fastdl-index.", ("nofastdl", name))
            elif remote is not None:
                url = f"{cfg['FASTDL_URL'].rstrip('/')}/maps/{quote(name)}.bsp.bz2"
                if _cached(("head", url), 600, lambda: _reachable(url)) is False:
                    add(WARNING, f"{name} cannot be downloaded", f"{url} does not answer correctly.", "Check that GitHub Pages is still switched on for the repo." if cfg["FASTDL_REPO"] else "Check that your FastDL host is up.", ("head", name))

    if _cached("update", 900, lambda: server.update_available(cfg)) is True:
        add(CRITICAL, "CS:S has been updated", "Players with the new version cannot join until the server is updated.", "Press Update.")
    if cfg["STATE"]:
        free = shutil.disk_usage(cfg.state if cfg.state.exists() else "/").free
        if free < 2e9:
            add(WARNING, "The disk is almost full", f"{free / 1e9:.1f} GB left.", "Delete old backups or maps.", ("disk",))
    done = selfupdate.last()
    if done.get("state") == "failed":
        add(WARNING, "The automatic update did not work", done.get("message") or "", f"Details: journalctl -u {selfupdate.UNIT}. "
            "Try again under Maintenance, or by hand with git pull && sudo ./install.sh.", ("selfupdate", str(done.get("at"))))
    elif done.get("state") == "postponed":
        add(INFO, "A new version of this program is waiting", done.get("title") or "", "It installs by itself once nobody is playing, "
            "or press Check for updates under Maintenance after everyone left.", ("selfupdate", done.get("latest") or ""))
    if not cfg["JOIN_PASSWORD"]:
        add(INFO, "Anyone can join", "No join password is set.", "Set JOIN_PASSWORD in /etc/css-surf/surf.conf and restart the server.")
    return out


# --------------------------------------------------------------------------- dismiss

def collect(cfg, st, service):
    try:
        dismissed = json.loads((cfg.state / "dismissed.json").read_text())
    except (OSError, ValueError):
        dismissed = {}
    order = {CRITICAL: 0, WARNING: 1, INFO: 2}
    found = [i for i in live(cfg, st, service) + from_logs(cfg)
             if i["id"] not in dismissed or (not i["live"] and i["last"] > dismissed[i["id"]])]
    return sorted(found, key=lambda i: (order[i["severity"]], -i["last"]))


def dismiss(cfg, issue_id):
    if not re.fullmatch(r"[0-9a-f]{12}", issue_id):
        raise SurfError("bad problem id")
    path = cfg.state / "dismissed.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = {}
    data = {k: v for k, v in data.items() if time.time() - v < 30 * 86400}
    data[issue_id] = time.time()
    write_atomic(path, json.dumps(data))
