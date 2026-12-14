#!/bin/bash
# Debian test machine without root or docker.
# container.sh up <dir> <rootfs.tar.gz> | sh <dir> <cmd...> | down <dir>
set -e
R=$(realpath -m "$2"); repo=$(cd "$(dirname "$0")/.." && pwd)
case $1 in
 up) mkdir -p "$R"; [ -d "$R/etc" ] || tar -xzf "$3" -C "$R" --exclude='dev/*'
     echo 'APT::Sandbox::User "root";' > "$R/etc/apt/apt.conf.d/99userns"
     cp /etc/resolv.conf "$R/etc/resolv.conf"; mkdir -p "$R/usr/local/bin" "$R/repo"
     cp "$repo/tests/shims/systemctl" "$R/usr/local/bin/systemctl"
     setsid unshare -Urmpf bash -c 'mount --rbind /dev "$1/dev"; mount -t proc proc "$1/proc"; mount -t tmpfs tmpfs "$1/run"; mount --bind "$2" "$1/repo"; mount -o remount,bind,ro "$1/repo"; exec chroot "$1" /usr/bin/sleep infinity' _ "$R" "$repo" </dev/null >/dev/null 2>&1 &
     for i in 1 2 3 4 5 6 7 8 9 10; do sleep .3; p=$(for q in $(pgrep -x sleep); do [ "$(readlink /proc/$q/root)" = "$R" ] && echo $q; done | head -1); [ -n "$p" ] && break; done
     echo "$p" > "$R.pid"; echo "up, pid $p";;
 sh) shift 2; exec nsenter -t "$(cat "$R.pid")" -U -m -p -r -w --preserve-credentials /usr/bin/env -i HOME=/root SURF_USER=root TERM=xterm DEBIAN_FRONTEND=noninteractive PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin "$@";;
 # KILL, because the first process of a container ignores a plain kill
 down) kill -KILL "$(cat "$R.pid")"; rm "$R.pid"; echo down;;
esac
