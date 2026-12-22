"""With the saved pairing: print is_on, current app, volume; send exactly one VOLUME_DOWN and one VOLUME_UP,
reporting the volume before and after each. Nothing else. Usage: .venv/bin/python tools/atv_probe.py [host]"""
import asyncio, os, sys
from androidtvremote2 import AndroidTVRemote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.75"
CERT, KEY = os.path.join(ROOT, "atv_cert.pem"), os.path.join(ROOT, "atv_key.pem")


def vol(r):
    v = r.volume_info or {}
    return f"{v.get('level')}/{v.get('max')} muted={v.get('muted')}"


async def settle(r, before, wait=3.0):
    """Wait for the TV to report a volume change (it pushes one), up to `wait` seconds."""
    for _ in range(int(wait * 10)):
        await asyncio.sleep(0.1)
        if r.volume_info != before:
            return
    

async def main():
    if not (os.path.exists(CERT) and os.path.exists(KEY)):
        sys.exit("not paired yet: run tools/atv_pair.py first")
    r = AndroidTVRemote("ActualControl", CERT, KEY, HOST, enable_ime=False)
    await r.async_connect()
    await asyncio.sleep(1.5)              # the TV sends its state just after connecting
    print("device_info:", r.device_info)
    print("is_on:", r.is_on, " current_app:", r.current_app)
    print("volume before:", vol(r))
    b = r.volume_info
    r.send_key_command("KEYCODE_VOLUME_DOWN")
    await settle(r, b)
    print("after VOLUME_DOWN:", vol(r))
    b = r.volume_info
    r.send_key_command("KEYCODE_VOLUME_UP")
    await settle(r, b)
    print("after VOLUME_UP:", vol(r))
    r.disconnect()


asyncio.run(main())
