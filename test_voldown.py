"""Send a single KEY_VOLDOWN using the saved token (no re-pairing)."""
import os
from samsungtvws import SamsungTVWS

HERE = os.path.dirname(os.path.abspath(__file__))
tv = SamsungTVWS(host="192.168.1.84", port=8002,
                 token_file=os.path.join(HERE, "token.txt"), timeout=10)
tv.send_key("KEY_VOLDOWN")
print("Sent KEY_VOLDOWN once.")
tv.close()
