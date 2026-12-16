#!/bin/sh
# Close YouTube cleanly (DIAL, sent from the phone) so nothing resumes behind a menu.
adb forward tcp:18022 tcp:8022 >/dev/null
ssh -p 18022 -i "$(dirname "$0")/../phone_key" -o BatchMode=yes u0_a209@127.0.0.1 'python -c "
import urllib.request as u
u.urlopen(u.Request(\"http://192.168.1.84:8080/ws/apps/YouTube/run\",method=\"DELETE\"),timeout=8)"' || true
