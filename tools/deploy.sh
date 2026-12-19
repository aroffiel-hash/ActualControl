#!/bin/bash
# Push server.py + movie_ctl.py + jellyfin.py to the phone, restart, and prove that what answers is what was pushed.
# Any mismatch, timeout or second server process aborts loudly. Never deploy any other way.
set -euo pipefail
cd "$(dirname "$0")/.."
PHONE=u0_a209@127.0.0.1
URL=${TV_SERVER:-http://192.168.1.81:8765}
# one known host key for both routes
OPTS=(-i phone_key -o BatchMode=yes -o ConnectTimeout=8 -o "HostKeyAlias=[127.0.0.1]:18022")
WIFI=192.168.1.81
die() { echo "DEPLOY FAILED: $*" >&2; exit 1; }

want() { shasum -a 256 "$1" | cut -c1-12; }
server=$(want server.py); movie=$(want movie_ctl.py); jf=$(want jellyfin.py)
python3 -m py_compile server.py movie_ctl.py jellyfin.py || die "does not compile"
.venv/bin/python tools/page_js_check.py >/dev/null || die "the page script does not parse (run tools/page_js_check.py)"
if ssh -p 8022 "${OPTS[@]}" "u0_a209@$WIFI" true 2>/dev/null; then
    PORT=8022 PHONE=u0_a209@$WIFI route=Wi-Fi
else
    adb forward tcp:18022 tcp:8022 >/dev/null || die "no answer over Wi-Fi and no phone on USB"
    PORT=18022 route="USB (Wi-Fi did not answer)"
fi
echo "deploying over $route"
remote() { ssh -p "$PORT" "${OPTS[@]}" "$PHONE" "$@"; }
scp -q -P "$PORT" "${OPTS[@]}" server.py movie_ctl.py jellyfin.py apps.default.json screen.default.json "$PHONE:tv/" || die "copy failed"
# the Screen section: what the TV app can draw (its manifest) and the tile pictures
scp -q -P "$PORT" "${OPTS[@]}" tv-app/scenes/manifest.json "$PHONE:tv/scenes_manifest.json" || die "copy failed"
ssh -p "$PORT" "${OPTS[@]}" "$PHONE" 'mkdir -p tv/thumbs' || die "ssh failed"
scp -q -P "$PORT" "${OPTS[@]}" assets/thumbs/*.jpg "$PHONE:tv/thumbs/" || die "copy failed"
# run.sh is replaced by rename, so the copy that is running is not changed under its feet
scp -q -P "$PORT" "${OPTS[@]}" run.sh "$PHONE:tv/run.sh.new" || die "copy failed"
changed=$(remote 'cmp -s tv/run.sh.new tv/run.sh || echo yes; mv tv/run.sh.new tv/run.sh') || die "could not place run.sh"
before=$(remote 'date +%s') || die "ssh failed"
if [ "$changed" = yes ]; then     # a new supervisor: stop the old one, then its server, then start it again
    remote 'pkill -f "[/]tv/run\.sh$"; pkill -f "^python server.py"; sleep 3
            nohup sh "$HOME/tv/run.sh" >/dev/null 2>&1 </dev/null & true' || die "could not restart run.sh"
else
    remote 'pkill -f "^python server.py"; true' || die "could not stop the old server"
fi

got=""
for _ in $(seq 30); do
    sleep 1
    got=$(curl -sf -m 3 "$URL/version" | python3 -c '
import json, sys
v = json.load(sys.stdin)
print(v["server"], v["movie_ctl"], v.get("jellyfin"), int(v["started"]))' 2>/dev/null) || continue
    read -r s m j started <<<"$got"
    [ "$s" = "$server" ] && [ "$m" = "$movie" ] && [ "$j" = "$jf" ] && [ "$started" -ge "$before" ] && break
    got=""
done
[ -n "$got" ] || die "no server with hash $server/$movie/$jf after 30 s: $(curl -s -m 3 "$URL/version" || true)"
count=$(remote 'pgrep -f "^python server.py" | wc -l' | tr -d ' ')
[ "$count" = 1 ] || die "$count server processes running, expected exactly 1"
.venv/bin/python tools/page_js_check.py "$URL/" >/dev/null || die "the live page script does not parse"
echo "deployed: server $server movie_ctl $movie jellyfin $jf, one process, restarted $started"
