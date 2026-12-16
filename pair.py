"""One-time pairing with the Samsung TV. Saves the token to token.txt.

The TV will show an on-screen "Allow" prompt. Accept it with the remote.
"""
import os
import sys

from samsungtvws import SamsungTVWS

TV_IP = "192.168.1.84"
TOKEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "token.txt")

if os.path.exists(TOKEN_FILE) and os.path.getsize(TOKEN_FILE) > 0:
    print(f"Token already exists at {TOKEN_FILE}. Delete it only if you really want to re-pair.")
    sys.exit(0)

tv = SamsungTVWS(
    host=TV_IP,
    port=8002,
    token_file=TOKEN_FILE,
    timeout=60,          # gives you time to press Allow on the TV
    name="MacVolumeCtl",  # name shown in the TV's allowed-devices list
)

print("Connecting... watch the TV and press ALLOW with the remote.")
tv.open()
print("Connected. Token:", "saved" if os.path.exists(TOKEN_FILE) else "NOT saved")
tv.close()
