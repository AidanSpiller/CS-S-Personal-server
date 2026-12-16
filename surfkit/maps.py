"""Maps on this server, maps in the FastDL repo, and their timer zones."""
import bz2
import json
import os
import re
import sqlite3
import time
import urllib.error
from pathlib import Path
from urllib.parse import quote

from .config import APP, MAP_NAME
from .util import SurfError, open_url, say

_tree = {"at": 0, "key": None, "files": None}


def installed(cfg):
    if not cfg.maps.exists():
        return []
    return sorted((p.stem for p in cfg.maps.glob("*.bsp") if p.stem.lower().startswith(("surf_", "bhop_", "kz_"))), key=str.lower)


INDEX = "index.json"     # the list of files, at the FastDL root next to maps/


def fastdl_files(cfg, refresh=False):
    """{path below the FastDL root: size}. Cached for five minutes.

    Read from index.json at the FastDL address, which works on any host. Until that file exists,
    falls back to listing FASTDL_REPO through the GitHub API."""
    key = (cfg["FASTDL_REPO"], cfg["FASTDL_URL"])
    if not refresh and _tree["files"] is not None and _tree["key"] == key and time.time() - _tree["at"] < 300:
        return _tree["files"]
    try:
        files = _from_index(cfg)
    except urllib.error.HTTPError as e:
        if e.code != 404 or not cfg["FASTDL_REPO"]:
            raise SurfError(f"could not read {INDEX} on FastDL: {e}") from e
        files = _from_github(cfg)
    _tree.update(at=time.time(), key=key, files=files)
    return files


def _from_index(cfg):
    url = f"{cfg['FASTDL_URL'].rstrip('/')}/{INDEX}"
    try:
        with open_url(url) as r:
            data = json.load(r)
    except urllib.error.HTTPError:
        raise
    except (OSError, ValueError) as e:
        raise SurfError(f"could not read {url}: {e}") from e
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        raise SurfError(f"{url} is not a FastDL index")
    return {str(k): int(v) for k, v in files.items() if isinstance(v, int)}


def _from_github(cfg):
    if not re.fullmatch(r"[\w.\-]+/[\w.\-]+", cfg["FASTDL_REPO"]):
        raise SurfError("FASTDL_REPO must look like owner/name")
    try:
        with open_url(f"https://api.github.com/repos/{cfg['FASTDL_REPO']}/git/trees/HEAD?recursive=1") as r:
            data = json.load(r)
    except (OSError, ValueError) as e:
        raise SurfError(f"could not read the FastDL repo on GitHub: {e}") from e
    # The Pages address ends in the folder that is the FastDL root, e.g. .../css-fastdl/cstrike
    repo = cfg["FASTDL_REPO"].split("/")[1]
    tail = cfg["FASTDL_URL"].rstrip("/").split("/" + repo, 1)
    prefix = tail[1].strip("/") + "/" if len(tail) == 2 and tail[1].strip("/") else ""
    return {n["path"][len(prefix):]: n.get("size", 0) for n in data.get("tree", [])
            if n["type"] == "blob" and n["path"].startswith(prefix)}


def build_index(root):
    """The index.json for a FastDL folder (the one holding maps/), as text."""
    root = Path(root)
    files = {p.relative_to(root).as_posix(): p.stat().st_size for p in sorted(root.rglob("*"))
             if p.is_file() and p.name != INDEX and not any(part.startswith(".") for part in p.relative_to(root).parts)}
    return json.dumps({"files": files}, indent=1, sort_keys=True) + "\n"


def fastdl_maps(cfg, refresh=False):
    out = {}
    for path, size in fastdl_files(cfg, refresh).items():
        m = re.fullmatch(r"maps/([^/]+)\.bsp\.bz2", path)
        if m and MAP_NAME.match(m.group(1)):
            out[m.group(1)] = size
    return out


def install(cfg, name, progress=say):
    """Download one map from FastDL, unpack it and move it into place when it is complete."""
    if not MAP_NAME.match(name):
        raise SurfError(f"not a valid map name: {name!r}")
    dest = cfg.maps / f"{name}.bsp"
    if dest.exists():
        return False
    cfg.maps.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    url = f"{cfg['FASTDL_URL'].rstrip('/')}/maps/{quote(name)}.bsp.bz2"
    progress(f"  downloading {name}")
    unpacker = bz2.BZ2Decompressor()
    try:
        with open_url(url, 60) as r, open(tmp, "wb") as f:
            for block in iter(lambda: r.read(1 << 20), b""):
                f.write(unpacker.decompress(block))
        if not unpacker.eof:
            raise SurfError(f"{name}: the download was cut off")
        with open(tmp, "rb") as f:
            if f.read(4) != b"VBSP":
                raise SurfError(f"{name}: the file on FastDL is not a map")
        os.replace(tmp, dest)
    except urllib.error.HTTPError as e:
        raise SurfError(f"{name}: FastDL answered {e.code} for {url}") from e
    except OSError as e:
        raise SurfError(f"{name}: {e}") from e
    finally:
        tmp.unlink(missing_ok=True)
    write_mapcycle(cfg)
    return True


def sync(cfg, progress=say):
    have = set(installed(cfg))
    missing = [m for m in fastdl_maps(cfg, refresh=True) if m not in have]
    failed = []
    for name in missing:
        try:
            install(cfg, name, progress)
        except SurfError as e:
            failed.append(str(e))
            progress(f"  {e}")
    progress(f"{len(missing) - len(failed)} new map(s), {len(have)} already here")
    if failed:
        raise SurfError(f"{len(failed)} map(s) could not be installed")


def write_mapcycle(cfg):
    names = installed(cfg)
    if names:
        (cfg.game / "cfg").mkdir(parents=True, exist_ok=True)
        (cfg.game / "cfg/mapcycle.txt").write_text("\n".join(names) + "\n")


# ---------------------------------------------------------------------- zones

INSERT = re.compile(r"^INSERT INTO `mapzones` \(([^)]*)\) VALUES \((.*)\);\s*$")


def _zone_lines(cfg):
    """(file, map, INSERT line) for every bundled zone, our own extra zones first."""
    for source in (APP / "server/zones/extra_zones.sql", cfg.state / "surfzones.sql"):
        if not source.exists():
            continue
        for line in source.read_text().splitlines():
            m = INSERT.match(line)
            if m:
                yield source, m.group(2).split("'", 2)[1], line


def bundled(cfg):
    """Names of the maps that have zones in the bundled files."""
    return {name for _, name, _ in _zone_lines(cfg)}


def import_zones(cfg, only=None):
    """Add bundled zones for every map that has none yet. Zones you made are never touched.
    Needs the server stopped: SourceMod keeps no lock timeout, so a write here could
    otherwise make it drop a record."""
    if not cfg.db.exists():
        raise SurfError("the timer has not created its database yet")
    db = sqlite3.connect(cfg.db, timeout=10)
    try:
        # Readers (the panel) never block the server's writes in WAL mode. It is stored in the file.
        db.execute("PRAGMA journal_mode=WAL")
        have = {r[0] for r in db.execute("SELECT DISTINCT map FROM mapzones")}
        taken = {}      # map: the file its zones come from, so two files never mix
        for source, name, line in _zone_lines(cfg):
            if name in have or (only and name not in only) or taken.setdefault(name, source) != source:
                continue
            db.execute(line)
        db.commit()
        return len(taken)
    finally:
        db.close()


def zone_info(cfg):
    """{lowercase map: {zones, stages, bonuses, tier}}"""
    if not cfg.db.exists():
        return {}
    db = sqlite3.connect(f"file:{quote(str(cfg.db))}?mode=ro", uri=True, timeout=3)
    try:
        info = {}
        for name, start, end, stages, bonuses in db.execute(
            "SELECT map, MAX(type=0 AND track=0), MAX(type=1 AND track=0), MAX(CASE WHEN type=2 AND track=0 THEN data ELSE 0 END),"
            " COUNT(DISTINCT CASE WHEN type=0 AND track>0 THEN track END) FROM mapzones GROUP BY map"):
            info[name] = {"zoned": bool(start and end), "stages": stages or 0, "bonuses": bonuses, "tier": None}
        for name, tier in db.execute("SELECT map, tier FROM maptiers"):
            if name in info:
                info[name]["tier"] = tier
        return info
    except sqlite3.Error:
        return {}
    finally:
        db.close()
