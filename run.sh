#!/data/data/com.termux/files/usr/bin/sh
# Supervisor: keep the TV remote server running, and keep the phone's Wi-Fi talking.
termux-wake-lock 2>/dev/null
export TV_CLIENT_NAME=PhoneTvRemote
cd "$HOME/tv" || exit 1

# Heartbeat: the sleeping phone once stopped answering. Every 20 s, one ping to the router and one to
# the Mac (the server writes its address to mac.ip). Only failures are logged.
heartbeat() {
  while true; do
    for host in 192.168.1.254 $(cat mac.ip 2>/dev/null); do
      ping -c1 -W1 "$host" >/dev/null 2>&1 || echo "[$(date '+%d %b %H:%M:%S')] no answer from $host" >> heartbeat.log
    done
    if [ "$(wc -l < heartbeat.log 2>/dev/null || echo 0)" -gt 2000 ]; then
      tail -n 1000 heartbeat.log > heartbeat.tmp && mv heartbeat.tmp heartbeat.log
    fi
    sleep 20
  done
}
heartbeat &
HB=$!
trap 'kill $HB 2>/dev/null' EXIT
trap 'exit' INT TERM

while true; do
  python server.py >> server.log 2>&1
  echo "[$(date)] server exited, restarting in 3s" >> server.log
  sleep 3
done
