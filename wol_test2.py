import socket, time, json, urllib.request
IP, MAC = "192.168.1.84", "8C:EA:48:6E:EC:4A"

def state():
    try:
        with urllib.request.urlopen(f"http://{IP}:8001/api/v2/", timeout=1.5) as r:
            return json.load(r)["device"].get("PowerState", "?")
    except Exception:
        return "unreachable"

b = bytes.fromhex(MAC.replace(":", ""))
pkt = b"\xff" * 6 + b * 16
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
targets = [("192.168.1.255", 9), ("192.168.1.255", 7), ("255.255.255.255", 9), (IP, 9), (IP, 7)]

def burst():
    for t in targets:
        try: s.sendto(pkt, t)
        except Exception: pass

req = urllib.request.Request("http://127.0.0.1:8765/key/KEY_POWER", method="POST")
print("power off:", urllib.request.urlopen(req, timeout=10).read().decode())

t0 = time.time(); seen_off = False; last = None
while time.time() - t0 < 45:
    burst()
    st = state()
    if st != last:
        print(f"  t+{time.time()-t0:4.1f}s  state={st}")
        last = st
    if st != "on":
        seen_off = True
    if seen_off and st == "on":
        print(f"TV WOKE via WoL at t+{time.time()-t0:.1f}s")
        break
    time.sleep(0.5)
else:
    print("TV did NOT wake via WoL (45s of packets)")
