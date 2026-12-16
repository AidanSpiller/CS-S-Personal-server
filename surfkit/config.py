"""Settings (/etc/css-surf/surf.conf) and file locations."""
import os
import re
import shlex
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
CONF = Path(os.environ.get("SURF_CONF", "/etc/css-surf/surf.conf"))

DEFAULTS = {
    "HOSTNAME": "Private Surf",
    "PORT": "27015",
    "MAXPLAYERS": "24",
    "JOIN_PASSWORD": "",
    "RCON_PASSWORD": "",
    "DEFAULT_MAP": "surf_beginner",
    "STEAM_RELAY": "0",
    "FASTDL_URL": "https://aidanspiller.github.io/css-fastdl/cstrike",
    "FASTDL_REPO": "AidanSpiller/css-fastdl",
    "PANEL_BIND": "0.0.0.0",
    "PANEL_PORT": "8080",
    "PANEL_PASSWORD_HASH": "",
    "BACKUP_KEEP": "14",
    "AUTO_UPDATE": "1",
    "ROOT": "/opt/css-surf",
    "STATE": "/var/lib/css-surf",
}

MAP_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,62}$")


def parse(text):
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, raw = line.split("=", 1)
        try:
            parts = shlex.split(raw)
        except ValueError:
            parts = [raw.strip()]
        values[key.strip()] = parts[0] if parts else ""
    return values


class Config:
    def __init__(self, values):
        self.values = {**DEFAULTS, **values}
        root, state = Path(self["ROOT"]), Path(self["STATE"])
        self.root, self.state = root, state
        self.server = root / "server"
        self.steamcmd = root / "steamcmd"
        self.game = self.server / "cstrike"
        self.sm = self.game / "addons/sourcemod"
        self.maps = self.game / "maps"
        self.db = self.sm / "data/sqlite/shavit.sq3"
        self.console = self.game / "console.log"
        self.cache = state / "cache"
        self.backups = state / "backups"
        self.events = state / "events.jsonl"
        self.port = int(self["PORT"])

    def __getitem__(self, key):
        return self.values[key]

    @classmethod
    def load(cls):
        try:
            return cls(parse(CONF.read_text()))
        except FileNotFoundError:
            return cls({})

    def set(self, **changes):
        """Change settings in the file, keeping comments and order."""
        lines = CONF.read_text().splitlines() if CONF.exists() else []
        left = dict(changes)
        for i, line in enumerate(lines):
            key = line.split("=", 1)[0].strip()
            if "=" in line and not line.lstrip().startswith("#") and key in left:
                lines[i] = f"{key}={shlex.quote(str(left.pop(key)))}"
        lines += [f"{k}={shlex.quote(str(v))}" for k, v in left.items()]
        tmp = CONF.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
        with os.fdopen(fd, "w") as f:
            f.write("\n".join(lines) + "\n")
        if CONF.exists():
            st = CONF.stat()
            try:
                os.chown(tmp, st.st_uid, st.st_gid)
            except PermissionError:
                pass
        os.replace(tmp, CONF)
        self.values.update({k: str(v) for k, v in changes.items()})
