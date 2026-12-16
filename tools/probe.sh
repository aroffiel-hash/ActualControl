# BUILD-TIME helpers for TV probes: source tools/probe.sh
k(){ [ "$1" = KEY_ENTER ] && { echo "REFUSED: OK only goes through eyes.Approver"; return 1; }; curl -s -m 15 -X POST http://192.168.1.81:8765/key/$1 >/dev/null; sleep ${2:-2}; }
g(){ python3 tools/eyes.py tools/golden/probes/$1.jpg | tail -1; }
apps(){ for p in youtube:111299001912 netflix:3201907018807; do echo "${p%:*} $(curl -s -m 5 http://192.168.1.84:8001/api/v2/applications/${p#*:} | python3 -I -c 'import sys,json;d=json.load(sys.stdin);print("running",d.get("running"),"visible",d.get("visible"))')"; done; }
