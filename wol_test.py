"""Power off via KEY_POWER, then try Wake-on-LAN, polling the REST state."""
import os, socket, time, json, urllib.request
from samsungtvws import SamsungTVWS

HERE = os.path.dirname(os.path.abspath(__file__))
IP, MAC = "192.168.1.84", "8C:EA:48:6E:EC:4A"

def state():
    try:
        with urllib.request.urlopen(f"http://{IP}:8001/api/v2/", timeout=3) as r:
            return json.load(r)["device"].get("PowerState", "?")
    except Exception as e:
        return f"unreachable"

def magic(mac):
    b = bytes.fromhex(mac.replace(":", ""))
    pkt = b"\xff" * 6 + b * 16
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    for target in (("192.168.1.255", 9), ("192.168.1.255", 7), (IP, 9)):
        s.sendto(pkt, target)
    s.close()

print("state before:", state())
tv = SamsungTVWS(host=IP, port=8002, token_file=os.path.join(HERE, "token.txt"), timeout=10)
tv.send_key("KEY_POWER")
tv.close()
print("sent KEY_POWER (off)")

for i in range(15):
    time.sleep(1)
    st = state()
    print(f"  t+{i+1}s: {st}")
    if st != "on":
        break
time.sleep(5)
print("state while off:", state())

print("sending magic packets...")
for n in range(3):
    magic(MAC); time.sleep(1)
t0 = time.time()
for i in range(30):
    time.sleep(1)
    st = state()
    print(f"  wake t+{i+1}s: {st}")
    if st == "on":
        print(f"TV WOKE via WoL in ~{time.time()-t0:.0f}s")
        break
else:
    print("TV did NOT wake via WoL")
