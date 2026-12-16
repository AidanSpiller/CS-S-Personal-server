#!/bin/bash
# Installs or upgrades the CS:S surf server on Debian 12/13. Run as root: sudo ./install.sh
# Running it again is safe: settings, records, maps and your own config edits are kept.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin     # plain "su" leaves out sbin
umask 022

ROOT=/opt/css-surf STATE=/var/lib/css-surf ETC=/etc/css-surf
SURF_USER=${SURF_USER:-surf}
here=$(cd "$(dirname "$0")" && pwd)

die() { echo "install: $*" >&2; exit 1; }
step() { printf '\n== %s\n' "$*"; }

[ "$(id -u)" = 0 ] || die "run this as root: sudo ./install.sh"
. /etc/os-release
[ "${ID:-}" = debian ] || [ "${ID_LIKE:-}" = debian ] || echo "Note: this is made for Debian, continuing on ${PRETTY_NAME:-an unknown system}."
[ "$(dpkg --print-architecture)" = amd64 ] || die "the CS:S server only runs on 64-bit Intel/AMD machines"

# Debian often gets a small system disk and a large /home. If only /home has the room, the server's files go there
# and $ROOT and $STATE become links to them. Choose a place yourself with: sudo DATA_DIR=/some/folder ./install.sh
NEED_GB=8
free_gb() { df -BM --output=avail "$1" | tail -1 | awk '{print int($1 / 1024)}'; }
if [ ! -e "$ROOT/server/srcds_linux" ]; then
  if [ ! -e "$ROOT" ] && [ ! -e "$STATE" ]; then
    if [ -z "${DATA_DIR:-}" ] && [ "$(free_gb /opt)" -lt "$NEED_GB" ] && [ "$(free_gb /home)" -ge "$NEED_GB" ]; then
      DATA_DIR=/home/css-surf
    fi
    if [ -n "${DATA_DIR:-}" ]; then
      [[ $DATA_DIR = /* ]] || die "DATA_DIR must be a full path"
      mkdir -p "$DATA_DIR"
      [ "$(free_gb "$DATA_DIR")" -ge "$NEED_GB" ] || die "needs about $NEED_GB GB free in $DATA_DIR, only $(free_gb "$DATA_DIR") GB there"
      echo "The server's files go to $DATA_DIR"
      mkdir -p "$DATA_DIR/program" "$DATA_DIR/state"
      ln -sfn "$DATA_DIR/program" "$ROOT"
      ln -sfn "$DATA_DIR/state" "$STATE"
    fi
  fi
  where=$ROOT; [ -e "$where" ] || where=/opt
  [ "$(free_gb "$where")" -ge "$NEED_GB" ] || die "needs about $NEED_GB GB free on /opt or /home, found $(free_gb /opt) GB and $(free_gb /home) GB"
fi

step "Installing packages"
apt-get update -qq
# 32-bit runtime for the game, sudo so the panel may restart the server
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
  ca-certificates lib32gcc-s1 lib32stdc++6 lib32z1 python3 sudo >/dev/null

step "Creating user and folders"
mkdir -p "$ROOT" "$STATE" "$ETC"
id "$SURF_USER" >/dev/null 2>&1 || useradd --system --create-home --home-dir "$STATE/home" --shell /usr/sbin/nologin "$SURF_USER"

if [ "$here" != "$ROOT/app" ]; then
  rm -rf "$ROOT/app.new"
  mkdir -p "$ROOT/app.new"
  cp -r "$here"/{surfctl,surfkit,panel,server,vendor,versions.json,systemd,install.sh} "$ROOT/app.new/"
  find "$ROOT/app.new" -name __pycache__ -prune -exec rm -rf {} +
  # Which version this is, so the panel can tell when GitHub has a newer one. The panel's own updater passes it
  # in; from a git clone it comes from git.
  commit=${SURF_COMMIT:-} changed=false
  if [ -z "$commit" ] && [ -e "$here/.git" ] && command -v git >/dev/null; then
    commit=$(git -c safe.directory="$here" -C "$here" rev-parse HEAD 2>/dev/null || true)
    [ -z "$(git -c safe.directory="$here" -C "$here" status --porcelain --untracked-files=no 2>/dev/null)" ] || changed=true
  fi
  COMMIT=$commit CHANGED=$changed python3 - "$ROOT/app.new/version.json" <<'PY'
import json, os, re, sys, time
commit = os.environ["COMMIT"] if re.fullmatch(r"[0-9a-f]{40}", os.environ["COMMIT"]) else None
json.dump({"commit": commit, "local_changes": os.environ["CHANGED"] == "true", "installed_at": time.time()}, open(sys.argv[1], "w"))
PY
  # root-owned: the game server and the panel can run this code but not change it
  chown -R root:root "$ROOT/app.new"
  chmod -R go-w "$ROOT/app.new"
  rm -rf "$ROOT/app.old"
  [ ! -d "$ROOT/app" ] || mv "$ROOT/app" "$ROOT/app.old"
  mv "$ROOT/app.new" "$ROOT/app"
  rm -rf "$ROOT/app.old"
fi
ln -sfn "$ROOT/app/surfctl" /usr/local/bin/surfctl

random() { python3 -c "import secrets;print(''.join(secrets.choice('abcdefghjkmnpqrstuvwxyz23456789') for _ in range($1)))"; }
ask() { # ask <question> <default> -> $answer
  answer=$2
  if [ -t 0 ]; then read -r -p "$1 [$2]: " answer; answer=${answer:-$2}; fi
}

panel_password=
if [ ! -f "$ETC/surf.conf" ]; then
  step "Settings (change them later in $ETC/surf.conf)"
  ask "Server name" "Private Surf"; name=$answer
  ask "Password friends need to join" "$(random 6)"; join=$answer
  ask "Password for the web panel (8 or more characters)" "$(random 14)"; panel_password=$answer
  [ "${#panel_password}" -ge 8 ] || die "the panel password needs at least 8 characters"
  umask 027
  NAME=$name JOIN=$join RCON=$(random 28) python3 - "$ETC/surf.conf" <<'PY'
import os, shlex, sys
q = lambda k: shlex.quote(os.environ[k])
open(sys.argv[1], "w").write(f"""# CS:S surf server settings. After a change: sudo surfctl restart
HOSTNAME={q('NAME')}
# Friends need this to join. Empty = anyone can join.
JOIN_PASSWORD={q('JOIN')}
MAXPLAYERS=24
PORT=27015
# Map after a fresh start. After a restart the server returns to the map it was on.
DEFAULT_MAP=surf_beginner
# 1 = join through Steam's relay: no port forwarding needed, but the address changes on every restart.
STEAM_RELAY=0

# Where players download maps from. The server reads the map list from index.json there;
# the GitHub repo is only used while that file does not exist yet, and can be left empty.
FASTDL_URL=https://aidanspiller.github.io/css-fastdl/cstrike
FASTDL_REPO=AidanSpiller/css-fastdl

# Web panel. Keep this on your own network: do not forward this port on your router.
PANEL_BIND=0.0.0.0
PANEL_PORT=8080
# Set with: sudo surfctl panel-password
PANEL_PASSWORD_HASH=

# 1 = every time the panel starts, install the newest version of this program from GitHub if there is one
# (as "git pull && sudo ./install.sh" would). Waits while players are on. 0 = only by hand.
AUTO_UPDATE=1

# How many data backups to keep.
BACKUP_KEEP=14
# Internal remote-console password, only used on this machine.
RCON_PASSWORD={q('RCON')}
""")
PY
  umask 022
fi
# $ROOT itself stays root-owned, or the game server could swap out the code that "sudo surfctl" runs
mkdir -p "$ROOT/server" "$ROOT/steamcmd"
chown root:root "$ROOT"
chown "$SURF_USER:" "$ROOT/server" "$ROOT/steamcmd" "$STATE"
chown -R "$SURF_USER:" "$ETC"
chmod 750 "$ETC" "$STATE"; chmod 640 "$ETC/surf.conf"
if [ -n "$panel_password" ]; then
  printf '%s\n' "$panel_password" | surfctl panel-password >/dev/null
  printf '\nWeb panel password: %s\nWrite it down now. Forgot it? sudo surfctl panel-password\n' "$panel_password"
fi

step "Installing services"
sctl=$(command -v systemctl)
printf '%s ALL=(root) NOPASSWD: %s start css-surf.service, %s stop css-surf.service, %s restart css-surf.service, %s reset-failed css-surf.service, %s start --no-block css-surf-selfupdate.service\n' \
  "$SURF_USER" "$sctl" "$sctl" "$sctl" "$sctl" "$sctl" > /etc/sudoers.d/css-surf.tmp
chmod 440 /etc/sudoers.d/css-surf.tmp
visudo -cqf /etc/sudoers.d/css-surf.tmp || die "sudo rule did not validate"
mv /etc/sudoers.d/css-surf.tmp /etc/sudoers.d/css-surf
for unit in "$here"/systemd/*; do sed "s/=surf$/=$SURF_USER/" "$unit" > "/etc/systemd/system/$(basename "$unit")"; done
systemctl daemon-reload
systemctl enable -q css-surf.service css-surf-panel.service css-surf-backup.timer
systemctl restart css-surf-panel.service
systemctl start css-surf-backup.timer

step "Setting up the game server (10 to 20 minutes the first time)"
surfctl setup

ip=$(hostname -I 2>/dev/null | awk '{print $1}')
port=$(sed -n 's/^PANEL_PORT=//p' "$ETC/surf.conf")
step "Done"
echo "Web panel:      http://${ip:-this-machine}:${port:-8080}"
[ -z "$panel_password" ] || echo "Panel password: $panel_password"
echo "Status:         sudo surfctl status"
