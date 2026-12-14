#!/bin/bash
# tests/build_e2e.sh <timer-src> <sourcemod-dir> <extra-include-dir> <out-dir>
# Builds the timer + surf_private with testhuman.inc injected. Output must never be deployed.
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd); src=$1 sm=$2 extra=$3 out=$4
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
cp -r "$src/addons/sourcemod/scripting" "$work/s"; mkdir -p "$out"
cp "$here/tests/scripting/testhuman.inc" "$work/s/include/"
cp "$here/server/scripting/surf_private.sp" "$here/tests/scripting/surf_selftest.sp" "$work/s/"
# after core.inc's own include guard
python3 - "$work/s/include/shavit/core.inc" "$work/s/shavit-core.sp" <<'P'
import sys,re
p=sys.argv[1]; s=open(p).read(); m=re.search(r'#define _shavit_core_included.*\n',s); assert m
open(p,'w').write(s[:m.end()]+'#include <sourcemod>\n#include <testhuman>\n'+s[m.end():])
p=sys.argv[2]; s=open(p).read(); assert '!gB_CookiesRetrieved[client]' in s
s=s.replace('!gB_CookiesRetrieved[client]','false')               # bots never get cookies
s=re.sub(r'(\w+)\.ReplicateToClient\(([^;]*)\);', r'if (GetClientNetworkable(client)) \1.ReplicateToClient(\2);', s)
s=s.replace('#include <sourcemod>','#include <sourcemod>\nstock bool GetClientNetworkable(int c) { return !IsFakeClient(c); }',1)
open(p,'w').write(s)
P
for f in core zones wr replay-recorder replay-playback checkpoints misc rankings hud stats; do
  "$sm/addons/sourcemod/scripting/spcomp64" "$work/s/shavit-$f.sp" -o="$out/shavit-$f.smx" -i="$work/s/include" -i="$extra" -i="$sm/addons/sourcemod/scripting/include" -v0
done
for f in surf_private surf_selftest; do
  "$sm/addons/sourcemod/scripting/spcomp64" "$work/s/$f.sp" -o="$out/$f.smx" -i="$work/s/include" -i="$extra" -i="$sm/addons/sourcemod/scripting/include" -v0
done
