#!/bin/bash
# Package tv-app/, push it to the TV and install it with the TV's own installer.
# (`tizen install` fails with a bare "Failed" on the file name with spaces; vd_appinstall shows the real result.)
# The TV must be On (docs/power.md). Needs the Tizen CLI on PATH (docs/tizen-setup.md).
# Usage: tools/tvapp_install.sh                      our app (tv-app/, package TvRmtBase1)
#        tools/tvapp_install.sh DIR PACKAGE          another built web app, e.g. Jellyfin's .buildResult (docs/jellyfin.md)
set -e
export PATH="$HOME/.package-manager/jdk/Contents/Home/bin:$HOME/tizen-studio/tools/ide/bin:$HOME/tizen-studio/tools:$PATH"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; TV=192.168.1.84:26101; OUT="$(mktemp -d)"
SRC="${1:-$ROOT/tv-app}"; PKG="${2:-TvRmtBase1}"
sdb connect $TV >/dev/null
tizen package -t wgt -s TV -o "$OUT" -- "$SRC" >/dev/null
rm -f "$SRC/.manifest.tmp"
mv "$OUT"/*.wgt "$OUT/app.wgt"
sdb -s $TV push "$OUT/app.wgt" /home/owner/share/tmp/sdk_tools/tmp/$PKG.wgt >/dev/null
sdb -s $TV shell 0 vd_appinstall $PKG /home/owner/share/tmp/sdk_tools/tmp/$PKG.wgt | grep -v "installing\["
rm -rf "$OUT"
