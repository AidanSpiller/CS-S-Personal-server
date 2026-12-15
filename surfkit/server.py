"""Run, stop and talk to the game server."""
import json
import os
import re
import sqlite3
import subprocess
import time
from datetime import datetime, timezone

from . import maps
from .rcon import Rcon, RconError
from .util import SurfError, open_url, say, write_atomic

UNIT = "css-surf.service"
APPID = 232330

SERVER_CFG = """// Written from /etc/css-surf/surf.conf every time the server starts.
// Change settings there, or put console variables in cfg/surf/custom.cfg.
hostname "{HOSTNAME}"
rcon_password "{RCON_PASSWORD}"
sv_password "{JOIN_PASSWORD}"
sv_downloadurl "{FASTDL}"
sv_allowdownload 1
sv_allowupload 0
net_maxfilesize 64
sv_lan 0
sv_pure 0
sv_consistency 0
sv_cheats 0
sv_rcon_maxfailures 10
sv_rcon_minfailures 10
sv_rcon_banpenalty 5
log on
sv_logflush 1
sv_logecho 0
sv_logbans 1
exec banned_user.cfg
exec banned_ip.cfg
writeid
writeip
"""


def systemctl(action):
    sudo = ["sudo", "-n"] if os.geteuid() != 0 else []
    if action != "stop":
        # After many crashes in a row systemd refuses to start the server until this is cleared.
        subprocess.run(sudo + ["systemctl", "reset-failed", UNIT], capture_output=True, timeout=30)
    r = subprocess.run(sudo + ["systemctl", action, UNIT], capture_output=True, text=True, timeout=90)
    if r.returncode:
        raise SurfError(f"could not {action} the server: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip()


def service_state():
    r = subprocess.run(["systemctl", "show", UNIT, "-p", "ActiveState,SubState,NRestarts,ActiveEnterTimestampMonotonic"],
                       capture_output=True, text=True, timeout=15)
    return dict(l.split("=", 1) for l in r.stdout.splitlines() if "=" in l)


def rcon(cfg, command, timeout=6):
    with Rcon("127.0.0.1", cfg.port, cfg["RCON_PASSWORD"], timeout) as r:
        return r.run(command)


_engine = {"at": 0.0, "map": None, "text": ""}


def status(cfg):
    """Live state from our plugin, plus the join address from the engine.
    Every answer also lands in the server log, so the long one is asked rarely once the address is known."""
    with Rcon("127.0.0.1", cfg.port, cfg["RCON_PASSWORD"], 4) as r:
        raw = r.run("surf_status")
        m = re.search(r'"map":"([^"]*)"', raw)
        name = m.group(1) if m else None
        known = "public IP from Steam" in _engine["text"] or cfg["STEAM_RELAY"] == "1"
        if not name or name != _engine["map"] or time.time() - _engine["at"] > (600 if known else 30):
            _engine.update(at=time.time(), map=name, text=r.run("status"))
    engine = _engine["text"]
    out = {"map": None, "players": [], "bots": []}
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith('{"t"'):
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row["t"] == "map":
            out.update({k: v for k, v in row.items() if k != "t"})
        elif row["t"] == "player":
            out["bots" if row["bot"] else "players"].append(row)
    out["plugin"] = out["map"] is not None
    if not out["plugin"]:
        m = re.search(r"^map\s+: (\S+)", engine, re.M)
        out["map"] = m.group(1) if m else None
    m = re.search(r"^version : (\d+)", engine, re.M)
    out["version"] = int(m.group(1)) if m else None
    relay = re.search(r"^udp/ip\s+: (169\.254\.\d+\.\d+:\d+)", engine, re.M)
    public = re.search(r"public IP from Steam: ([\d.]+)", engine)
    out["address"] = relay.group(1) if relay else (f"{public.group(1)}:{cfg.port}" if public else None)
    out["relay"] = bool(relay)
    out["secure"] = bool(re.search(r"^version : .*\bsecure$", engine, re.M)) and "insecure" not in engine
    return out


# What our own checks leave in the server log: surf_status answers and the engine's "status" block.
_OWN_CHECKS = re.compile(r'''^(\{"t":".*|rcon\ from\ "127\.0\.0\.1:\d+":\ command\ "(surf_status|status)"
    |(hostname|version\ |udp/ip\ \ |steamid\ |map\ \ \ \ \ |tags\ \ \ \ |players\ |edicts\ \ ):\ .*
    |\#\ userid\ name\ .*|\#\ +\d+\ ".*)\r?\n''', re.M | re.X)


def console_since(cfg, after):
    """(readable log text, position to continue from, whether the text starts a new view)"""
    if not cfg.console.exists():
        return "", 0, False
    size = cfg.console.stat().st_size
    start = after if 0 <= after <= size else max(0, size - 60000)
    with open(cfg.console, "rb") as f:
        f.seek(start)
        chunk = f.read(200000)
    end = chunk.rfind(b"\n") + 1
    if end or len(chunk) < 200000:
        chunk = chunk[:end]         # a half written line waits for the next call
    text = chunk.decode("utf-8", "replace")
    if start != after and start > 0:
        text = text.partition("\n")[2]      # starts somewhere inside a line
    return _OWN_CHECKS.sub("", text), start + len(chunk), start != after


def change_map(cfg, name):
    if name not in maps.installed(cfg):
        raise SurfError(f"{name} is not installed")
    try:
        rcon(cfg, f"changelevel {name}")
    except RconError:
        pass  # the connection often drops while the map loads
    for _ in range(30):
        time.sleep(1)
        try:
            if status(cfg)["map"] == name:
                return
        except RconError:
            continue
    raise SurfError(f"the server did not come up on {name}; see the Problems list")


# ------------------------------------------------------------------ systemd hooks

def _clean(v):
    return re.sub(r'["\r\n;]', "", v)


def _read(path):
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def last_map(cfg):
    return _read(cfg.sm / "data/surf_lastmap.txt").strip()


def prepare(cfg):
    """Everything that has to be right before srcds starts. Returns the map to start on."""
    values = {k: _clean(cfg[k]) for k in ("HOSTNAME", "RCON_PASSWORD", "JOIN_PASSWORD")}
    if not values["RCON_PASSWORD"]:
        raise SurfError("RCON_PASSWORD is empty in surf.conf")
    write_atomic(cfg.game / "cfg/server.cfg", SERVER_CFG.format(FASTDL=_clean(cfg["FASTDL_URL"]).rstrip("/") + "/", **values), 0o640)
    maps.write_mapcycle(cfg)
    # srcds is not running yet, so this is the safe moment to give newly installed maps their bundled zones.
    if cfg.db.exists():
        try:
            maps.import_zones(cfg)
        except (SurfError, sqlite3.Error, OSError) as e:
            event(cfg, "zones-failed", error=str(e))     # never keep the server from starting
    if cfg.console.exists():
        os.replace(cfg.console, cfg.console.with_name("console.prev.log"))

    # Come back to the map we were on - unless that map keeps killing the server.
    have = maps.installed(cfg)
    last = last_map(cfg)
    if last in have:
        if last == cfg["DEFAULT_MAP"] or recent_crashes(cfg, last) < 3:
            return last
        event(cfg, "fallback", map=last)
    return cfg["DEFAULT_MAP"] if cfg["DEFAULT_MAP"] in have else (have[0] if have else "cs_office")


def run(cfg):
    """Replace this process with srcds (called by systemd)."""
    (cfg.state / "stopping").unlink(missing_ok=True)
    start_map = prepare(cfg)
    home = os.environ.get("HOME", str(cfg.state))
    sdk = os.path.join(home, ".steam/sdk32")
    os.makedirs(sdk, exist_ok=True)
    link = os.path.join(sdk, "steamclient.so")
    if not os.path.lexists(link):
        os.symlink(cfg.steamcmd / "linux32/steamclient.so", link)
    args = ["./srcds_linux", "-game", "cstrike", "-console", "-condebug", "-port", str(cfg.port), "-strictportbind", "-nohltv",
            "-maxplayers", cfg["MAXPLAYERS"], "+ip", "0.0.0.0"]
    if cfg["STEAM_RELAY"] == "1":
        args += ["-enablefakeip", "+sv_use_steam_networking", "1"]
    args += ["+map", start_map]
    os.chdir(cfg.server)
    env = dict(os.environ, LD_LIBRARY_PATH=".:bin", HOME=home)
    os.execve(args[0], args, env)


def quit_server(cfg):
    """Clean shutdown so plugins can save. systemd signals the process as soon as this returns."""
    (cfg.state / "stopping").touch()
    try:
        rcon(cfg, "quit", 4)
    except RconError:
        return
    pid = os.environ.get("MAINPID", "")
    end = time.time() + 12
    while pid and os.path.exists(f"/proc/{pid}") and time.time() < end:
        time.sleep(0.2)


def exited(cfg):
    """Runs after every exit; anything but a requested stop is recorded as a crash."""
    flag = cfg.state / "stopping"
    if flag.exists():
        flag.unlink()
        return
    result, code, status_ = (os.environ.get(k, "") for k in ("SERVICE_RESULT", "EXIT_CODE", "EXIT_STATUS"))
    if result == "success":
        return
    # An early crash leaves no console log yet, so the two are read separately.
    tail = _read(cfg.console).splitlines()[-25:]
    event(cfg, "crash", map=last_map(cfg), result=result, code=code, status=status_, tail=tail)


def events(cfg, since):
    try:
        lines = cfg.events.read_text().splitlines()[-500:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e["at"] >= since:
            out.append(e)
    return out


def recent_crashes(cfg, name, minutes=10):
    return sum(e["kind"] == "crash" and e.get("map") == name for e in events(cfg, time.time() - minutes * 60))


def trim_console(cfg, limit=50_000_000):
    """The engine reopens the log for every write, so it can be rotated while the server runs."""
    try:
        if cfg.console.stat().st_size > limit:
            os.replace(cfg.console, cfg.console.with_name("console.prev.log"))
    except OSError:
        pass


def event(cfg, kind, **data):
    cfg.state.mkdir(parents=True, exist_ok=True)
    with open(cfg.events, "a") as f:
        f.write(json.dumps({"at": time.time(), "kind": kind, **data}) + "\n")


# ------------------------------------------------------------------ health, updates

def wait_healthy(cfg, timeout=150):
    """Wait until the server answers with our plugin and the timer running."""
    deadline, why = time.time() + timeout, "it never answered"
    while time.time() < deadline:
        time.sleep(3)
        try:
            st = status(cfg)
        except RconError as e:
            why = str(e)
            continue
        if st["plugin"] and st.get("timer"):
            if not st.get("broken"):
                # zones arrive a few seconds after the map
                if not st["start"] and st["uptime"] < 20 and maps.zone_info(cfg).get(st["map"].lower(), {}).get("zoned"):
                    why = "the timer zones did not load"
                    continue
                return st
            why = "not running: " + st["broken"]
        else:
            why = "the game runs but the timer plugins did not load"
    raise SurfError(f"server is not healthy after {timeout}s: {why}")


def local_version(cfg):
    try:
        m = re.search(r"PatchVersion=([\d.]+)", (cfg.game / "steam.inf").read_text())
        return int(m.group(1).replace(".", "")) if m else None
    except OSError:
        return None


def update_available(cfg):
    """True when Steam no longer accepts this version: updated clients cannot join until it is updated."""
    version = local_version(cfg)
    if not version:
        return False
    with open_url(f"https://api.steampowered.com/ISteamApps/UpToDateCheck/v1/?appid=240&version={version}", 10) as r:
        answer = json.load(r)["response"]
    return bool(answer.get("success")) and not answer.get("up_to_date", True)


def update_game(cfg):
    say("Updating the game server through SteamCMD (about 2.4 GB the first time)")
    cmd = [str(cfg.steamcmd / "steamcmd.sh"), "+force_install_dir", str(cfg.server), "+login", "anonymous",
           "+app_update", str(APPID), "validate", "+quit"]
    for attempt in range(1, 5):
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        shown, done = -10.0, False
        for line in proc.stdout:
            m = re.search(r"progress: ([\d.]+)", line)
            if m and float(m.group(1)) - shown >= 10:
                shown = float(m.group(1))
                say(f"  {shown:.0f}%")
            if "Success! App" in line:
                done = True
            elif "ERROR!" in line:
                say("  " + line.strip())
        proc.wait()
        if done:
            return
        # SteamCMD regularly fails right after it has updated itself; trying again is normal.
        say(f"  SteamCMD did not finish (attempt {attempt} of 4)")
        time.sleep(3)
    raise SurfError("SteamCMD could not install the game server")


def stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
