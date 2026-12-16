"""Build the mod stack (Metamod, SourceMod, timer, our plugin) and put it on the server.

Building happens in a scratch folder; the live server is only touched by deploy().
deploy() remembers the checksum of every file it wrote, so a config file you edited
is recognised later and left alone (the new default lands next to it as *.new)."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from .config import APP
from .util import SurfError, download, say, sha256, untar, write_atomic

# Stock plugins that fight with endless maps or with the timer's own map chooser.
DISABLED_STOCK = ["nextmap", "funcommands", "funvotes", "basevotes"]
# wrsh: needs a third-party site, retries every 10s and floods the error log.
# mark: paint tool, MySQL only. tas: not a normal surf feature. timelimit: maps are endless.
# zones-json: needs extra libraries, zones come from the database.
SKIP_TIMER = {"shavit-wrsh", "shavit-mark", "shavit-tas", "shavit-timelimit", "shavit-zones-json"}
# Edited by people, so never overwritten once changed.
USER_EDITABLE = ("addons/sourcemod/configs/", "cfg/")
# Edits here are a mistake: these are rewritten every time.
ALWAYS_OURS = ("cfg/surf/overrides.cfg", "addons/sourcemod/configs/databases.cfg")

DATABASES = '''// Written by css-surf.
"Databases"
{
	"driver_default"		"sqlite"
	"storage-local"
	{
		"driver"			"sqlite"
		"database"			"sourcemod-local"
	}
	"clientprefs"
	{
		"driver"			"sqlite"
		"database"			"clientprefs-sqlite"
	}
	"shavit"
	{
		"driver"			"sqlite"
		"database"			"shavit"
	}
}
'''


def versions():
    return {k: v for k, v in json.loads((APP / "versions.json").read_text()).items() if not k.startswith("_")}


def fetch(cfg, name, spec):
    vendored = APP / "vendor" / spec["vendor"] if "vendor" in spec else None
    if vendored and vendored.exists():
        if sha256(vendored) != spec["sha256"]:
            raise SurfError(f"vendor/{spec['vendor']} is damaged (checksum mismatch)")
        return vendored
    cached = cfg.cache / spec["url"].rsplit("/", 1)[-1]
    if not (cached.exists() and sha256(cached) == spec["sha256"]):
        say(f"  downloading {name} {spec['version']}")
        download(spec["url"], cached, spec["sha256"])
    return cached


def unpack(archive, dest):
    dest.mkdir(parents=True, exist_ok=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for n in z.namelist():
                if n.startswith("/") or ".." in Path(n).parts:
                    raise SurfError(f"unsafe path in {archive.name}: {n}")
            z.extractall(dest)
    else:
        untar(archive, dest)


def _compile(spcomp, source, out, includes):
    cmd = [str(spcomp), str(source), f"-o={out}", "-v2"] + [f"-i={i}" for i in includes]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode or not out.exists():
        errors = [l for l in (r.stdout + r.stderr).splitlines() if "error" in l.lower()]
        raise SurfError(f"could not compile {source.name}: " + ("; ".join(errors[:3]) or r.stderr[-300:]))


def build(cfg):
    """Return a folder laid out like cstrike/ with everything compiled and configured."""
    say("Building the mod stack")
    cfg.state.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="build-", dir=cfg.state))
    try:
        stage = work / "stage"
        v = versions()
        for name in ("metamod", "sourcemod"):
            unpack(fetch(cfg, name, v[name]), stage)
        for name in ("surftimer", "eventqueuefix", "closestpos"):
            unpack(fetch(cfg, name, v[name]), work / name)
        timer = next((work / "surftimer").iterdir())
        shutil.copy(timer / "sql/surfzones.sql", cfg.state / "surfzones.sql")
        evq, cpos = work / "eventqueuefix", work / "closestpos"
        sm = stage / "addons/sourcemod"

        for sub in ("addons", "materials", "models", "sound"):
            shutil.copytree(timer / sub, stage / sub, dirs_exist_ok=True)
        shutil.copytree(cpos / "addons", stage / "addons", dirs_exist_ok=True)
        shutil.copy(evq / "plugins/eventqueuefix.smx", sm / "plugins/")
        shutil.copy(evq / "gamedata/eventfix.games.txt", sm / "gamedata/")
        # Our own gamedata wins over the timer's: a CS:S update can break offsets before the pinned timer is updated.
        for f in sorted((APP / "server/gamedata").glob("*.txt")):
            shutil.copy(f, sm / "gamedata" / f.name)

        scripting = sm / "scripting"
        shutil.copy(APP / "server/scripting/surf_private.sp", scripting)
        includes = [timer / "addons/sourcemod/scripting/include", evq / "scripting/include", scripting / "include"]
        sources = sorted((timer / "addons/sourcemod/scripting").glob("shavit-*.sp"))
        for src in [s for s in sources if s.stem not in SKIP_TIMER] + [scripting / "surf_private.sp"]:
            say(f"  compiling {src.stem}")
            _compile(scripting / "spcomp64", src, sm / "plugins" / (src.stem + ".smx"), includes)

        for p in DISABLED_STOCK:
            f = sm / "plugins" / (p + ".smx")
            if f.exists():
                (sm / "plugins/disabled").mkdir(exist_ok=True)
                f.rename(sm / "plugins/disabled" / f.name)
        # The 64-bit loader only produces an error on the 32-bit server.
        (stage / "addons/metamod_x64.vdf").unlink(missing_ok=True)

        styles = sm / "configs/shavit-styles.cfg"
        text = styles.read_text()
        text, n = re.subn(r'("enabled"\s+)"1"(\s+"name"\s+"TAS")', r'\1"-1"\2', text)
        if n != 1:
            raise SurfError("could not switch off the TAS style: the timer's styles file changed layout")
        styles.write_text(text)

        # The timer's hint box already shows the time; the coloured one is drawn right on top of it.
        hud = sm / "configs/shavit-coloredhud.cfg"
        text, n = re.subn(r'("Timer"\s*\{\s*"enabled"\s+)"1"', r'\1"0"', hud.read_text())
        if n != 1:
            say("  could not switch off the second on-screen timer, players can do it with !ctimer")
        hud.write_text(text)

        (sm / "configs/databases.cfg").write_text(DATABASES)
        shutil.copytree(APP / "server/cfg", stage / "cfg/surf", dirs_exist_ok=True)
        return work, stage
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise


def deploy(cfg, stage):
    manifest_path = cfg.state / "manifest.json"
    old = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    new, kept = {}, []
    for src in sorted(p for p in stage.rglob("*") if p.is_file()):
        rel = src.relative_to(stage).as_posix()
        dest = cfg.game / rel
        digest = sha256(src)
        new[rel] = digest
        if dest.exists() and rel.startswith(USER_EDITABLE) and rel not in ALWAYS_OURS:
            current = sha256(dest)
            if current != digest and current != old.get(rel):
                # edited by hand (or there before us): keep it
                if old.get(rel) != digest:
                    shutil.copy(src, dest.with_name(dest.name + ".new"))
                    kept.append(rel)
                continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        shutil.copy(src, tmp)
        os.replace(tmp, dest)
    for rel in set(old) - set(new):
        f = cfg.game / rel
        if f.exists() and (not rel.startswith(USER_EDITABLE) or sha256(f) == old[rel]):
            f.unlink()
    write_atomic(manifest_path, json.dumps(new))
    write_atomic(cfg.state / "installed.json", json.dumps({k: v["version"] for k, v in versions().items()}))
    for rel in kept:
        say(f"  kept your edited {rel} (new default saved as {Path(rel).name}.new)")


def build_and_deploy(cfg):
    work, stage = build(cfg)
    try:
        say("Installing it on the server")
        deploy(cfg, stage)
    finally:
        shutil.rmtree(work, ignore_errors=True)
