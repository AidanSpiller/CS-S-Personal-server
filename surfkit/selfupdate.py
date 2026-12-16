"""Keeps this program itself up to date from GitHub.

The panel asks for a check every time it starts. The check and the install run as root in their own service
(css-surf-selfupdate.service), because installing restarts the panel. Updating does the same as
`git pull && sudo ./install.sh`: a backup, the newest mods, and a restart of the server.

Where updates come from is fixed here, in root-owned code, and not in surf.conf: the game server's user can
change that file, and must not be able to make root install something else."""
import json
import os
import shutil
import subprocess
import time
import urllib.error

from . import server
from .config import APP
from .rcon import RconError
from .util import SurfError, download, open_url, say, untar, write_atomic

REPO = "AidanSpiller/CS-S-Personal-server"
BRANCH = "main"
UNIT = "css-surf-selfupdate.service"
API = f"https://api.github.com/repos/{REPO}"
SOON = 600          # seconds: the panel starts no new check while the last one is this recent
# /opt/css-surf, which only root can change. Not cfg.root: that comes from surf.conf, and root writes and deletes here.
HOME = APP.parent


def installed(app=APP):
    """version.json, written by install.sh: the commit this copy was installed from."""
    try:
        data = json.loads((app / "version.json").read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def status_path():
    return HOME / "update.json"     # the game server's user can read it, not change it


def last():
    try:
        data = json.loads(status_path().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _get(url):
    with open_url(url, 20) as r:
        return json.load(r)


def check(app=APP):
    """Compares this copy with the newest version on GitHub. Changes nothing."""
    here = installed(app)
    sha = here.get("commit")
    if not sha:
        return {"state": "unknown", "message": "This copy was installed without version information, so it cannot tell whether it is the newest. "
                "Update it once by hand: git pull && sudo ./install.sh"}
    if here.get("local_changes"):
        return {"state": "local", "commit": sha, "message": "This copy was installed from a folder with changes of your own, so it is not replaced automatically."}
    try:
        head = _get(f"{API}/commits/{BRANCH}")
        latest = head["sha"]
        if latest == sha:
            return {"state": "current", "commit": sha, "latest": latest}
        diff = _get(f"{API}/compare/{sha}...{latest}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {"state": "local", "commit": sha, "message": f"The installed version ({sha[:7]}) is not on GitHub, so it is left alone."}
        raise SurfError(f"GitHub answered {e.code} while checking for updates") from e
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise SurfError(f"could not check GitHub for updates: {e}") from e
    if diff.get("status") != "ahead":
        return {"state": "local", "commit": sha, "latest": latest,
                "message": f"The installed version ({sha[:7]}) is not an older version of {BRANCH}, so it is left alone."}
    message = (head.get("commit") or {}).get("message", "").strip().splitlines()
    return {"state": "available", "commit": sha, "latest": latest, "behind": diff.get("ahead_by", 0),
            "title": message[0][:120] if message else "", "date": ((head.get("commit") or {}).get("committer") or {}).get("date")}


def _players(cfg):
    try:
        return len(server.status(cfg)["players"])
    except (RconError, OSError, KeyError):
        return 0


def run(cfg, force=False):
    """Check, and install the newest version if there is one. Run as root by the service."""
    if os.geteuid() != 0:
        raise SurfError("installing an update needs root: sudo surfctl self-update")
    result = {"at": time.time()}
    work = HOME / "update-work"

    def save(**changes):
        result.update(changes)
        write_atomic(status_path(), json.dumps(result))

    try:
        info = check()
        result.update(info)
        if info["state"] != "available":
            say({"current": f"Up to date ({info.get('commit', '')[:7]})"}.get(info["state"], info.get("message", "")))
            return save()
        n = _players(cfg)
        if n and not force:
            say(f"A new version is ready, but {n} player(s) are on. It installs once the server is empty.")
            return save(state="postponed", message=f"{n} player{'s are' if n > 1 else ' is'} on the server")
        say(f"Updating from {info['commit'][:7]} to {info['latest'][:7]}: {info.get('title', '')}")
        save(state="installing")
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(mode=0o700)
        archive = download(f"https://codeload.github.com/{REPO}/tar.gz/{info['latest']}", work / "source.tar.gz", timeout=120)
        untar(archive, work / "source")
        top = [p for p in (work / "source").iterdir() if p.is_dir()]
        if len(top) != 1 or not (top[0] / "install.sh").is_file():
            raise SurfError("the download does not look like this server's files")
        # install.sh restarts the panel and, if the game server runs, updates it with a backup first
        r = subprocess.run(["bash", str(top[0] / "install.sh")], cwd=top[0], stdin=subprocess.DEVNULL,
                           env={**os.environ, "SURF_COMMIT": info["latest"]})
        if r.returncode:
            raise SurfError(f"install.sh stopped with an error (code {r.returncode}), see: journalctl -u {UNIT}")
        save(state="updated", commit=info["latest"], message="")
        say("Update installed")
    except Exception as e:      # noqa: BLE001 - whatever went wrong, the panel has to be able to show it
        save(state="failed", message=str(e) or type(e).__name__)
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)


def start(cfg):
    """From the panel: run the check in the root service, without waiting for it."""
    r = subprocess.run(["sudo", "-n", "systemctl", "start", "--no-block", UNIT], capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise SurfError(f"could not start the update check: {(r.stderr or r.stdout).strip()}. Run sudo ./install.sh once to allow it.")


def busy():
    r = subprocess.run(["systemctl", "show", UNIT, "-p", "ActiveState"], capture_output=True, text=True, timeout=15)
    return r.stdout.strip() in ("ActiveState=activating", "ActiveState=active", "ActiveState=reloading")


def summary(cfg):
    """For the panel: what runs here and what the last check found."""
    here, done = installed(), last()
    return {"commit": here.get("commit"), "installed_at": here.get("installed_at"), "auto": cfg["AUTO_UPDATE"] == "1",
            "checking": busy(), **{k: done.get(k) for k in ("state", "at", "latest", "title", "message", "behind")}}
