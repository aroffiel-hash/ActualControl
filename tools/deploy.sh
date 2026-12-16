#!/bin/bash
# Push server.py + movie_ctl.py to the phone, restart, and prove that what answers is what was pushed.
# Any mismatch, timeout or second server process aborts loudly. Never deploy any other way.
set -euo pipefail
cd "$(dirname "$0")/.."
PHONE=u0_a209@127.0.0.1
URL=${TV_SERVER:-http://192.168.1.81:8765}
OPTS=(-i phone_key -o BatchMode=yes -o ConnectTimeout=8)
die() { echo "DEPLOY FAILED: $*" >&2; exit 1; }

want() { shasum -a 256 "$1" | cut -c1-12; }
server=$(want server.py); movie=$(want movie_ctl.py)
python3 -m py_compile server.py movie_ctl.py || die "does not compile"
adb forward tcp:18022 tcp:8022 >/dev/null || die "no phone on USB"
scp -q -P 18022 "${OPTS[@]}" server.py movie_ctl.py apps.default.json "$PHONE:tv/" || die "copy failed"
# run.sh is replaced by rename, so the copy that is running is not changed under its feet
scp -q -P 18022 "${OPTS[@]}" run.sh "$PHONE:tv/run.sh.new" || die "copy failed"
ssh -p 18022 "${OPTS[@]}" "$PHONE" 'mv tv/run.sh.new tv/run.sh' || die "could not place run.sh"
before=$(ssh -p 18022 "${OPTS[@]}" "$PHONE" 'date +%s') || die "ssh failed"
ssh -p 18022 "${OPTS[@]}" "$PHONE" 'pkill -f "^python server.py"; true' || die "could not stop the old server"

got=""
for _ in $(seq 30); do
    sleep 1
    got=$(curl -sf -m 3 "$URL/version" | python3 -c '
import json, sys
v = json.load(sys.stdin)
print(v["server"], v["movie_ctl"], int(v["started"]))' 2>/dev/null) || continue
    read -r s m started <<<"$got"
    [ "$s" = "$server" ] && [ "$m" = "$movie" ] && [ "$started" -ge "$before" ] && break
    got=""
done
[ -n "$got" ] || die "no server with hash $server/$movie after 30 s: $(curl -s -m 3 "$URL/version" || true)"
count=$(ssh -p 18022 "${OPTS[@]}" "$PHONE" 'pgrep -f "^python server.py" | wc -l' | tr -d ' ')
[ "$count" = 1 ] || die "$count server processes running, expected exactly 1"
echo "deployed: server $server movie_ctl $movie, one process, restarted $started"
