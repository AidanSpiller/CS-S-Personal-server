"""The bigger jobs: first setup, updates with automatic rollback, admins, FastDL pack."""
import bz2
import os
import re
import secrets
import hashlib
import shutil

from . import backup, maps, mods, server
from .rcon import RconError
from .util import SurfError, download, say, write_atomic

STEAMCMD = "https://steamcdn-a.akamaihd.net/client/installer/steamcmd_linux.tar.gz"


def hash_password(password):
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt:{salt.hex()}:{key.hex()}"


def check_password(password, stored):
    try:
        _, salt, key = stored.split(":")
        got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
        return secrets.compare_digest(got, bytes.fromhex(key))
    except ValueError:
        return False


def running():
    return server.service_state().get("ActiveState") in ("active", "activating", "reloading")


def setup(cfg):
    """First install. Safe to run again: finished steps are quick, your data is kept."""
    if not (cfg.steamcmd / "steamcmd.sh").exists():
        say("Installing SteamCMD")
        archive = download(STEAMCMD, cfg.cache / "steamcmd_linux.tar.gz")
        mods.unpack(archive, cfg.steamcmd)
    was_running = running()
    if was_running:
        return update(cfg)
    server.update_game(cfg)
    mods.build_and_deploy(cfg)
    say("Getting your maps from FastDL")
    try:
        maps.sync(cfg)
    except SurfError as e:
        say(f"  {e} - continuing, you can retry with: surfctl sync-maps")
    if not cfg.db.exists():
        say("First start, so the timer can create its database")
        server.systemctl("start")
        server.wait_healthy(cfg)
        server.systemctl("stop")
    say(f"Added timer zones for {maps.import_zones(cfg)} maps")
    say("Starting the server")
    server.systemctl("start")
    st = server.wait_healthy(cfg)
    say(f"Running: {st['map']}, {st['stages']} stages" if st["stages"] else f"Running: {st['map']}")


def update(cfg, game=True, with_mods=True):
    """Backup, update, check. If the server does not come up healthy the old mods are put back."""
    work = stage = None
    if with_mods:
        work, stage = mods.build(cfg)       # fails here = nothing has been touched yet
    try:
        if cfg.db.exists():
            backup.backup_data(cfg, "before-update")
        snapshot = backup.snapshot_mods(cfg)
        server.systemctl("stop")
        try:
            if game:
                server.update_game(cfg)
            if stage:
                mods.deploy(cfg, stage)
            if cfg.db.exists():
                maps.import_zones(cfg)
            server.systemctl("start")
            st = server.wait_healthy(cfg)
        except SurfError as problem:
            if not snapshot:
                server.systemctl("start")
                raise
            say(f"The update did not work: {problem}")
            say("Putting the previous mods back")
            server.systemctl("stop")
            backup.restore(cfg, snapshot)
            server.systemctl("start")
            try:
                server.wait_healthy(cfg)
            except SurfError as again:
                raise SurfError(f"update failed ({problem}) and the old mods do not run either ({again}). If CS:S itself was "
                                "just updated, SourceMod or the timer needs a newer version: see versions.json") from problem
            raise SurfError(f"update undone, the server runs on the previous mods. Reason: {problem}") from problem
        say(f"Update finished, running {st['map']}")
    finally:
        if work:
            shutil.rmtree(work, ignore_errors=True)


def restore(cfg, name):
    if not backup.NAME.match(name) or not (cfg.backups / name).exists():
        raise SurfError(f"no such backup: {name}")
    if name.startswith("data-") and cfg.db.exists():
        backup.backup_data(cfg, "before-restore")
    server.systemctl("stop")
    try:
        backup.restore(cfg, name)
    finally:
        server.systemctl("start")
    server.wait_healthy(cfg)


# --------------------------------------------------------------------------- admins

STEAM2 = re.compile(r"^STEAM_[0-5]:([01]):(\d{1,10})$")


def steam2(text):
    """Accept STEAM_0:1:23, [U:1:47], a SteamID64 or a profile link with the id in it."""
    text = text.strip()
    m = STEAM2.match(text)
    if m:
        return f"STEAM_0:{m.group(1)}:{m.group(2)}"
    m = re.match(r"^\[?U:1:(\d+)\]?$", text)
    if m:
        n = int(m.group(1))
        return f"STEAM_0:{n & 1}:{n >> 1}"
    m = re.search(r"(7656119\d{10})", text)
    if m:
        n = int(m.group(1)) - 76561197960265728
        return f"STEAM_0:{n & 1}:{n >> 1}"
    raise SurfError("not a Steam ID. Use STEAM_0:1:23..., the 17-digit number, or a steamcommunity.com/profiles/... link")


def _admin_file(cfg):
    return cfg.sm / "configs/admins_simple.ini"


def admins(cfg):
    try:
        text = _admin_file(cfg).read_text()
    except OSError:
        return []
    return re.findall(r'^\s*"(STEAM_\d:\d:\d+)"\s+"[^"]*z[^"]*"', text, re.M)


def set_admin(cfg, steamid, on=True, name=""):
    sid = steam2(steamid)
    path = _admin_file(cfg)
    lines = path.read_text().splitlines() if path.exists() else []
    lines = [l for l in lines if not re.match(r'^\s*"%s"' % re.escape(sid), l)]
    if on:
        comment = re.sub(r"[^\w \-.]", "", name)[:40]
        lines.append(f'"{sid}" "99:z"' + (f" // {comment}" if comment else ""))
    write_atomic(path, "\n".join(lines) + "\n")
    try:
        server.rcon(cfg, "sm_reloadadmins")
    except RconError:
        pass
    return sid


# --------------------------------------------------------------------------- FastDL

def fastdl_pack(cfg, dest):
    """The timer's own sounds and graphics, compressed for the FastDL repo."""
    count = total = 0
    sources = [p for rel in ("materials/shavit", "materials/decals/paint", "materials/expert_zone", "models/expert_zone",
                             "sound/shavit", "sound/expert_zone") for p in (cfg.game / rel).rglob("*") if p.is_file()]
    for src in sources:
        if src.suffix == ".txt":
            continue
        out = dest / "cstrike" / (src.relative_to(cfg.game).as_posix() + ".bz2")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(bz2.compress(src.read_bytes()))
        count, total = count + 1, total + out.stat().st_size
    say(f"{count} files ({total / 1e6:.1f} MB) written to {dest}")
    say("Copy the cstrike folder into your FastDL repo, commit and push.")


def fastdl_index(folder):
    """Write index.json, the list of files surfkit reads, into a FastDL folder or a repo holding cstrike/."""
    root = folder / "cstrike" if (folder / "cstrike").is_dir() else folder
    if not (root / "maps").is_dir():
        raise SurfError(f"no maps folder in {root}")
    (root / maps.INDEX).write_text(maps.build_index(root))
    say(f"wrote {root / maps.INDEX}. Upload it with the maps.")
