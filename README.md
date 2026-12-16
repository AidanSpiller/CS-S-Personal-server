# Private CS:S surf server

A Counter-Strike: Source surf server for a Debian 12 or 13 VM, with a surf timer, stage records and
replays, saveloc, FastDL from GitHub, and a web panel to look after it.

## Install

You need a 64-bit Intel/AMD Debian VM with about 8 GB free disk and 2 GB RAM. On it:

```
sudo apt install git
git clone https://github.com/AidanSpiller/CS-S-Personal-server.git
cd CS-S-Personal-server
sudo ./install.sh
```

If your Debian has no `sudo`, use `su -` first and run `./install.sh`.

It asks for a server name, the password friends need to join, and a password for the web panel. The rest
runs by itself: the game (about 2.4 GB), the mods, your maps and their timer zones. At the end it prints
the address of the web panel.

If the system disk is too small but `/home` has the room, everything big goes to `/home/css-surf` by itself. To pick
the place yourself: `sudo DATA_DIR=/some/folder ./install.sh`.

To install a newer version of this repo later, run `git pull && sudo ./install.sh` in the same folder. Records,
settings, maps and your own config edits are kept. After that first time, the panel does this by itself (see
*Updates of this program* below).

The game, maps, records and passwords are not in this repo. The first two are downloaded during the install, the
others stay on the VM.

## Let friends join

1. On your router, forward **UDP 27015** to the VM. Nothing else: not TCP 27015, and not the panel's port 8080.
2. Send them the line under **Join** in the panel. They paste it in the CS:S console.

If the VM uses NAT networking in VirtualBox or VMware, switch it to *bridged* so it gets its own address.

Can't forward a port? Set `STEAM_RELAY=1` in `/etc/css-surf/surf.conf` and run `sudo surfctl restart`.
Friends then join through Steam, but the address changes with every restart, so copy it from the panel again.

## Web panel

`http://<vm address>:8080`, for your own network only.

| Tab | What it does |
|---|---|
| Overview | Problems found, who is playing, map switch, join line |
| Maps | Every map on the server and on FastDL, install new ones |
| Records | Records per map, stage and bonus |
| Console | Live server log and commands |
| Maintenance | Start/stop, update, backups, admins |

**Problems** shows crashes, plugin errors, plugins that did not load, maps without zones, maps friends cannot
download, required CS:S updates and low disk space, each with what to do about it. A dismissed problem comes
back only if it happens again.

**Make yourself admin** first: join the server, then press *Make admin* next to your name in the panel.

### As a Windows app

`windows/` has the source of a small app that shows the panel in its own window, remembers the server's address and
reconnects by itself when the VM was off. To build `CSS Surf Panel.exe`, open PowerShell in that folder and run:

```
powershell -ExecutionPolicy Bypass -File build.ps1
```

It needs nothing beyond Windows 10 or 11. If the server's address changes, click the icon in the top left corner of the window
and choose *Change server address...*.

## In game

| Type in chat | |
|---|---|
| `!r` | Back to the start |
| `!s 3` / `!b 1` | Go to stage 3 / bonus 1 |
| `!saveloc`, `!tele` | Save a spot, go back to it |
| `!teleprev`, `!telenext` | Choose another saved spot |
| `!wr`, `!wrcp`, `!bwr` | Map, stage and bonus records |
| `!pb`, `!cpr` | Your best time, compared with the record |
| **`!srep 3`** | **Spectate the record of stage 3** (without a number: your current stage) |
| `!wrep`, `!brep 1` | Spectate the map or bonus record |
| `!replay` | Menu with all replays |
| `!rank`, `!top`, `!rr` | Ranks and the latest records |
| `!spec`, `!hide`, `!hud`, `!nc` | Spectate, hide players, HUD options, noclip |
| `!chud` | Coloured speed, time and time difference on screen: switch on or off, move, recolour |

A run that used `!tele` or noclip is practice and never counts as a record.

Admins also have `!settier 3` (all maps start as tier 1), `!zones` (draw or edit zones) and `!map surf_kitsune`.

## Maps

Maps come from the FastDL repo `AidanSpiller/css-fastdl`. To add one:

1. Compress it with `bzip2 surf_name.bsp` and push it to `cstrike/maps/` in that repo.
   The repo then updates `cstrike/index.json` by itself within a minute or two.
2. In the panel: **Maps**, *Check FastDL again*, then install it.

The server learns which maps exist from `index.json` at the FastDL address, so FastDL can live anywhere
that serves plain files (GitHub Pages, Cloudflare R2, Backblaze B2, your own web server). Away from GitHub,
run `surfctl fastdl-index <folder>` after adding maps and upload `index.json` with them, then set
`FASTDL_URL` (and leave `FASTDL_REPO` empty) in `/etc/css-surf/surf.conf`. Without an `index.json`, the server
falls back to listing `FASTDL_REPO` through the GitHub API.

Keep upper and lower case the same everywhere, because GitHub treats `surf_Name` and `surf_name` as different files.

Zones for 900+ maps are included, and every server start adds the included zones for any map that has none yet.
If a new map has none, the panel says so, and you can draw them with `!zones`.
Zones for `surf_mesa` and `surf_AirControl_v3` were adapted from other versions of those maps. AirControl's bonus
was left out because its zones did not fit this version.

**Faster first join.** The timer's own sounds and graphics are not in your FastDL repo yet, so players get them slowly
from the server itself. To put them on FastDL, run this and push the result:

```
sudo surfctl fastdl-pack ~/css-fastdl
```

## Updates

When Valve updates CS:S, the panel says so. Press **Update now** (or `sudo surfctl update`). It makes a backup,
updates the game and mods, and checks that the timer really runs. If it does not, the previous mods are put back.

The mods are fixed versions in `versions.json`, so nothing changes unless you change it. The one thing that
cannot be undone is the game itself: Valve only offers the newest version. If a CS:S update breaks the mods, wait for
a SourceMod or timer fix and put its new address and checksum in `versions.json`, then run `install.sh` again.

### Updates of this program

Every time the panel starts (so also after every reboot of the VM), it asks GitHub whether `main` of this repo is newer
than what is installed. If it is, it installs it the same way `git pull && sudo ./install.sh` would: a backup, the
newest mods, and a restart of the server and the panel. If players are on, it waits until the server is empty.
**Maintenance**, *Check for updates* does the same right away, and `sudo surfctl self-update --check` only tells
you whether there is something new.

It only updates a copy that was installed from an unchanged clone of `main` (or by itself). A copy installed from
another branch, or with changes of your own, is left alone. To switch it off, set `AUTO_UPDATE=0` in
`/etc/css-surf/surf.conf`. If an update fails, Problems says so; the details are in
`journalctl -u css-surf-selfupdate`.

## Where things are

| | |
|---|---|
| `/etc/css-surf/surf.conf` | Name, passwords, player limit, ports, FastDL address |
| `/opt/css-surf/server/cstrike/cfg/surf/custom.cfg` | Your own game settings. Runs last, never overwritten |
| `/opt/css-surf/server/cstrike/addons/sourcemod/configs/` | Timer settings. Your edits are kept, new defaults are saved next to them as `.new` |
| `/var/lib/css-surf/backups/` | Backups, made every night at 05:00 and before every update |

After changing `surf.conf`: `sudo surfctl restart`.

## Command line

`sudo surfctl status`, `start`, `stop`, `restart`, `map <name>`, `maps`, `sync-maps`, `update`, `backup`,
`backups`, `restore <name>`, `admin add <Steam ID>`, `rcon "<command>"`, `panel-password`, `self-update`. `surfctl -h` explains each one.

## If something is wrong

- **Panel does not open:** `systemctl status css-surf-panel`, `journalctl -u css-surf-panel -n 50`
- **Server does not start:** `sudo surfctl status`, `journalctl -u css-surf -n 50`. The game's own log is `/opt/css-surf/server/cstrike/console.log`
- **Friends cannot connect, you can:** the port forward. It must be UDP 27015 to the VM's address.
- **Forgot the panel password:** `sudo surfctl panel-password`

## Remove it

```
sudo systemctl disable --now css-surf css-surf-panel css-surf-backup.timer
sudo rm -rf /opt/css-surf /etc/css-surf /etc/systemd/system/css-surf* /etc/sudoers.d/css-surf /usr/local/bin/surfctl
```

Records and backups stay in `/var/lib/css-surf` until you delete that too. If the server was put on `/home`, delete
`/home/css-surf` as well; your records are in there, under `state`.

## Made with

[Shavit-Surf-Timer](https://github.com/bhopppp/Shavit-Surf-Timer), based on
[shavit's bhoptimer](https://github.com/shavitush/bhoptimer) · [SourceMod](https://www.sourcemod.net) ·
[Metamod:Source](https://www.metamodsource.net). How to test changes: `tests/README.md`.
