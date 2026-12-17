#!/usr/bin/env python3
"""BUILD-TIME ONLY: small tile thumbnails for the remote's Screen section, cropped from panel photos (tools/eyes.py),
each <= 30 KB, written to assets/thumbs/<id>.jpg (deploy.sh copies them to the phone).
Usage: make_thumbs.py id=photo.jpg [id=photo.jpg ...]"""
import io, os, sys
from PIL import Image

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "thumbs")
W, H, LIMIT = 320, 180, 30 * 1024

for arg in sys.argv[1:]:
    name, path = arg.split("=", 1)
    im = Image.open(path).convert("RGB")
    w, h = im.size
    im = im.crop((int(w * .06), int(h * .1), int(w * .94), int(h * .94)))    # drop the bezel and most room glare
    cw, ch = im.size
    if cw / ch > W / H:                                                        # cover 16:9
        nw = int(ch * W / H); im = im.crop(((cw - nw) // 2, 0, (cw - nw) // 2 + nw, ch))
    else:
        nh = int(cw * H / W); im = im.crop((0, (ch - nh) // 2, cw, (ch - nh) // 2 + nh))
    im = im.resize((W, H), Image.LANCZOS)
    for q in (82, 74, 66, 58, 50, 42):
        buf = io.BytesIO(); im.save(buf, "JPEG", quality=q, optimize=True, progressive=True)
        if buf.tell() <= LIMIT:
            break
    with open(os.path.join(OUT, name + ".jpg"), "wb") as f:
        f.write(buf.getvalue())
    print(name, buf.tell(), "bytes, q", q)
