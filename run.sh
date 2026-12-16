#!/data/data/com.termux/files/usr/bin/sh
# Supervisor: keep the TV remote server running, and keep the phone's Wi-Fi talking.
termux-wake-lock 2>/dev/null
export TV_CLIENT_NAME=PhoneTvRemote
cd "$HOME/tv" || exit 1

# Heartbeat: the sleeping phone once stopped answering. Every 20 s, one ping to the router and one to
# the Mac (the server writes its address to mac.ip). Failures are logged, and "alive" every 5 min.
# The file heartbeat.off switches it off, for comparison tests.
heartbeat() {
  last=$(date +%s)
  alive=$last
  echo "[$(date '+%d %b %H:%M:%S')] heartbeat started" >> heartbeat.log
  while true; do
    # a round takes about 20 s; a much longer one means the phone froze this loop, so say for how long
    now=$(date +%s)
    [ $((now - last)) -gt 45 ] && echo "[$(date '+%d %b %H:%M:%S')] heartbeat stalled: $((now - last)) s since the last round" >> heartbeat.log
    last=$now
    # one line every 5 minutes, so that silence in the log means frozen, not healthy
    if [ $((now - alive)) -ge 300 ]; then
      echo "[$(date '+%d %b %H:%M:%S')] alive" >> heartbeat.log
      alive=$now
    fi
    [ -e heartbeat.off ] && { sleep 20; continue; }
    for host in 192.168.1.254 $(cat mac.ip 2>/dev/null); do
      ping -c1 -W1 "$host" >/dev/null 2>&1 || echo "[$(date '+%d %b %H:%M:%S')] no answer from $host" >> heartbeat.log
    done
    if [ "$(wc -l < heartbeat.log 2>/dev/null || echo 0)" -gt 2000 ]; then
      tail -n 1000 heartbeat.log > heartbeat.tmp && mv heartbeat.tmp heartbeat.log
    fi
    sleep 20
  done
}
# A second sshd, so that deploys work over Wi-Fi: this address and localhost only, and only the keys in
# door_keys. It runs under its own name (tvdoor) so that the other project's sshd script, which counts
# and kills processes called sshd, leaves it alone. Public key only, from the shared sshd_config.
door() {
  bin=${PREFIX:-/data/data/com.termux/files/usr}/bin
  [ -e "$bin/tvdoor" ] || ln -s "$bin/sshd" "$bin/tvdoor"
  while true; do
    # its own PID file, checked against the process's command line (pgrep -x misses it on this phone)
    if [ -s door_keys ] && ! grep -qs tvdoor "/proc/$(cat tvdoor.pid 2>/dev/null)/cmdline" && ip -4 addr 2>/dev/null | grep -q 'inet 192\.168\.1\.81/'; then
      "$bin/tvdoor" -o ListenAddress=192.168.1.81 -o ListenAddress=127.0.0.1 -o "AuthorizedKeysFile=$PWD/door_keys" \
        -o "PidFile=$PWD/tvdoor.pid" -E door.log
    fi
    sleep 30
  done
}
heartbeat &
HB=$!
door &
DOOR=$!
trap 'kill $HB $DOOR 2>/dev/null' EXIT
trap 'exit' INT TERM

while true; do
  python server.py >> server.log 2>&1
  echo "[$(date)] server exited, restarting in 3s" >> server.log
  sleep 3
done
