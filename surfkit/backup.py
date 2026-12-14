"""Backups of everything that cannot be downloaded again, and rollback of the mods."""
import re
import shutil
import sqlite3
import tarfile
import tempfile
from pathlib import Path

from .util import SurfError, say, untar
from .server import stamp

NAME = re.compile(r"^(data|mods)-[\w\-]+\.tar\.gz$")
# relative to cstrike/
DATA = ["addons/sourcemod/data/replaybot", "addons/sourcemod/data/coloredhud-config", "addons/sourcemod/data/surf_lastmap.txt",
        "addons/sourcemod/configs/admins_simple.ini", "addons/sourcemod/configs/admins.cfg",
        "addons/sourcemod/configs/admin_groups.cfg", "cfg/surf/custom.cfg", "cfg/banned_user.cfg", "cfg/banned_ip.cfg"]
SQLITE = "addons/sourcemod/data/sqlite"


def listing(cfg):
    if not cfg.backups.exists():
        return []
    files = [p for p in cfg.backups.iterdir() if NAME.match(p.name)]
    return [{"name": p.name, "size": p.stat().st_size, "at": p.stat().st_mtime, "kind": p.name.split("-")[0]}
            for p in sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)]


def _prune(cfg, kind, keep):
    for item in [b for b in listing(cfg) if b["kind"] == kind][keep:]:
        (cfg.backups / item["name"]).unlink()


def _write(cfg, name, fill):
    cfg.backups.mkdir(parents=True, exist_ok=True)
    dest, tmp = cfg.backups / name, cfg.backups / (name + ".part")
    try:
        with tarfile.open(tmp, "w:gz", compresslevel=5, dereference=True) as t:     # links as plain files
            fill(t)
        tmp.rename(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest


def backup_data(cfg, label="manual"):
    """Records, replays, zones, admins and your own settings. Safe while people play."""
    def fill(t):
        with tempfile.TemporaryDirectory(dir=cfg.state) as tmp:
            for db in (cfg.game / SQLITE).glob("*.sq3"):
                copy = Path(tmp) / db.name
                src, dst = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10), sqlite3.connect(copy)
                with dst:
                    src.backup(dst)
                src.close()
                dst.close()
                t.add(copy, f"{SQLITE}/{db.name}")
        for rel in DATA:
            if (cfg.game / rel).exists():
                t.add(cfg.game / rel, rel)
    dest = _write(cfg, f"data-{stamp()}-{label}.tar.gz", fill)
    _prune(cfg, "data", max(1, int(cfg["BACKUP_KEEP"])))
    say(f"Backup saved: {dest.name} ({dest.stat().st_size / 1e6:.1f} MB)")
    return dest.name


def snapshot_mods(cfg):
    """All plugins, extensions and configs, for undoing a failed update."""
    if not (cfg.game / "addons").exists():
        return None

    def skip(info):
        parts = info.name
        return None if parts.startswith(("addons/sourcemod/data", "addons/sourcemod/logs")) else info

    def fill(t):
        for rel in ("addons", "cfg"):
            t.add(cfg.game / rel, rel, filter=skip)
        for f in ("manifest.json", "installed.json"):
            if (cfg.state / f).exists():
                t.add(cfg.state / f, f"_state/{f}")
    dest = _write(cfg, f"mods-{stamp()}.tar.gz", fill)
    _prune(cfg, "mods", 3)
    return dest.name


def restore(cfg, name):
    """Put a backup back. The server must be stopped."""
    if not NAME.match(name) or not (cfg.backups / name).exists():
        raise SurfError(f"no such backup: {name}")
    with tempfile.TemporaryDirectory(dir=cfg.state) as tmp:
        tmp = Path(tmp)
        untar(cfg.backups / name, tmp)
        if name.startswith("mods-"):
            for rel in ("plugins", "extensions", "gamedata", "bin"):
                shutil.rmtree(cfg.sm / rel, ignore_errors=True)
            for f in (tmp / "_state").glob("*.json"):
                shutil.copy(f, cfg.state / f.name)
            shutil.rmtree(tmp / "_state", ignore_errors=True)
        else:
            # leftover journals belong to the old database and would corrupt the restored one
            for f in (cfg.game / SQLITE).glob("*.sq3-*"):
                f.unlink()
            if (tmp / "addons/sourcemod/data/replaybot").exists():
                shutil.rmtree(cfg.sm / "data/replaybot", ignore_errors=True)
        shutil.copytree(tmp, cfg.game, dirs_exist_ok=True)
    say(f"Restored {name}")
