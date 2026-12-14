# Tests

**Unit tests**, no server needed: `python3 -m unittest discover -s tests`

**Full run with a simulated player.** `scripting/surf_selftest.sp` adds a fake client that the timer treats as a human, so
records and replays can be tested without the game. `e2e.py` plays surf_beginner with it: joins, sets map and stage records,
beats them, spectates them, uses saveloc. Only for a test server, as it writes fake records.

```
tests/build_e2e.sh <timer source> <sourcemod dir> <extra include dir> <out>   # compile the test plugins
# copy <out>/*.smx into the test server's addons/sourcemod/plugins, restart it, then
tests/e2e.py 127.0.0.1 27015 <rcon password>
```

Afterwards delete `surf_selftest.smx` and run `surfctl update --mods`.

**Throwaway Debian without root:** `pull_rootfs.py trixie-slim rootfs.tar.gz`, `container.sh up <dir> rootfs.tar.gz`, then
`container.sh sh <dir> <command>`. Everything in it runs as root with a stand-in for systemd (`shims/systemctl`), which hides mistakes in
file ownership, sudo and service behaviour. Before relying on a change to those, install it in a real VM: the Debian *genericcloud* image
runs in QEMU even without KVM, and a full install there takes about ten minutes.

**Zones** for a map in `server/zones/extra_zones.sql`: start the map on a test server and use `st_zones` (what the timer loaded),
`st_spawns` and `st_point x y z` (is a player stuck there).
