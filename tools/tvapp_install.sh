#!/bin/bash
# Package tv-app/, push it to the TV and install it with the TV's own installer.
# (`tizen install` fails with a bare "Failed" on the file name with spaces; vd_appinstall shows the real result.)
# The TV must be On (docs/power.md). Needs the Tizen CLI on PATH (docs/tizen-setup.md).
set -e
export PATH="$HOME/.package-manager/jdk/Contents/Home/bin:$HOME/tizen-studio/tools/ide/bin:$HOME/tizen-studio/tools:$PATH"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; TV=192.168.1.84:26101; OUT="$(mktemp -d)"
sdb connect $TV >/dev/null
tizen package -t wgt -s TV -o "$OUT" -- "$ROOT/tv-app" >/dev/null
rm -f "$ROOT/tv-app/.manifest.tmp"
mv "$OUT/TV Remote Base.wgt" "$OUT/tvbase.wgt"
sdb -s $TV push "$OUT/tvbase.wgt" /home/owner/share/tmp/sdk_tools/tmp/tvbase.wgt >/dev/null
sdb -s $TV shell 0 vd_appinstall TvRmtBase1 /home/owner/share/tmp/sdk_tools/tmp/tvbase.wgt | grep -v "installing\["
rm -rf "$OUT"
