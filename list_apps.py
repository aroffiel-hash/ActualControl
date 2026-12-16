import os, json
from samsungtvws import SamsungTVWS
HERE = os.path.dirname(os.path.abspath(__file__))
tv = SamsungTVWS(host="192.168.1.84", port=8002, token_file=os.path.join(HERE, "token.txt"), timeout=15)
apps = tv.app_list()
print(json.dumps(apps, indent=1, ensure_ascii=False)[:4000])
tv.close()
