"""Pair this Mac with an Android TV (androidtvremote2). The TV shows a PIN; type it here (stdin).
Saves atv_cert.pem / atv_key.pem in the repo root (git-ignored), prints the device info, exits.
Sends no key. Usage: .venv/bin/python tools/atv_pair.py [host]"""
import asyncio, os, sys
from androidtvremote2 import AndroidTVRemote, CannotConnect, ConnectionClosed, InvalidAuth

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.75"
CERT, KEY = os.path.join(ROOT, "atv_cert.pem"), os.path.join(ROOT, "atv_key.pem")


async def main():
    remote = AndroidTVRemote("ActualControl", CERT, KEY, HOST)
    if await remote.async_generate_cert_if_missing():
        print("made a new client certificate", flush=True)
    name, mac = await remote.async_get_name_and_mac()
    print(f"TV: {name}  MAC: {mac}", flush=True)
    for attempt in range(3):
        await remote.async_start_pairing()
        print("A PIN should now be on the TV screen. Type it and press Enter:", flush=True)
        pin = (await asyncio.get_running_loop().run_in_executor(None, sys.stdin.readline)).strip()
        try:
            await remote.async_finish_pairing(pin)
            break
        except InvalidAuth:
            print("wrong PIN, starting again", flush=True)
        except ConnectionClosed:
            print("the TV closed the pairing, starting again", flush=True)
    else:
        sys.exit("pairing failed")
    print("paired", flush=True)
    await remote.async_connect()          # connecting is only to read the device info; no key is sent
    print("device_info:", remote.device_info, flush=True)
    print("is_on:", remote.is_on, " current_app:", remote.current_app, " volume:", remote.volume_info, flush=True)
    remote.disconnect()


try:
    asyncio.run(main())
except CannotConnect as e:
    sys.exit(f"cannot connect to {HOST}: {e}")
