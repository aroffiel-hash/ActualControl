#!/usr/bin/env python3
"""BUILD-TIME ONLY: judge each recorded sound run by reading the TV's own label with tesseract,
independently of eyes.py. Outcomes: pass, fail (read another mode), unreadable, not_reached
(the list never opened). Usage: end_state.py RUNDIR ..."""
import glob, os, re, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

MODES = {"standard": r"ndar", "adaptive": r"adaptab", "amplify": r"amplif"}
# two passes: plain grey, and high contrast so the focused row (thin grey on white) is readable
PASSES = ["", ",lut=y='clip((val-190)*5,0,255)'"]


def ocr(path):
    return subprocess.run(["/opt/homebrew/bin/tesseract", path, "-", "--psm", "11", "tsv"],
                          capture_output=True, text=True, timeout=60).stdout


def lines(tsv):
    """Words grouped into visual rows by height, left to right."""
    words = []
    for row in tsv.splitlines()[1:]:
        c = row.split("\t")
        if len(c) == 12 and c[11].strip() and float(c[10]) > 30:
            words.append((int(c[7]) + int(c[9]) // 2, int(c[6]), c[11]))
    out = []
    for y, x, w in sorted(words):
        if out and y - out[-1][0] <= 22:
            out[-1][1].append((x, w))
        else:
            out.append([y, [(x, w)]])
    return [" ".join(w for _, w in sorted(ws)).lower() for _, ws in out]


def judge(video):
    want = os.path.basename(video).split("_")[1].split(".")[0]
    with tempfile.TemporaryDirectory() as tmp:
        for n, extra in enumerate(PASSES):
            subprocess.run(["/opt/homebrew/bin/ffmpeg", "-v", "error", "-i", video, "-vf",
                            "fps=2,crop=1300:720:380:110,scale=1950:-1,format=gray" + extra,
                            os.path.join(tmp, f"{n}_%04d.png")], check=True)
        with ThreadPoolExecutor(8) as pool:
            per_pass = [list(pool.map(lambda f: lines(ocr(f)), sorted(glob.glob(os.path.join(tmp, f"{n}_*.png")))))
                        for n in range(len(PASSES))]
    read = [a + b for a, b in zip(*per_pass)]
    # list open = "Amplificar" on a line that is not the row itself, plus "adaptable" in the same frame
    listed = [i for i, t in enumerate(read)
              if any("amplif" in l and "modo" not in l for l in t) and any("adaptab" in l for l in t)]
    if not listed:
        return want, "not_reached", None
    seen = []
    for t in read[listed[-1] + 1:]:
        for l in t:
            if "modo" in l and "son" in l:
                seen += [m for m, pat in MODES.items() if re.search(pat, l.split("modo", 1)[1])]
    if not seen:
        return want, "unreadable", None
    return want, "pass" if set(seen) == {want} else "fail", sorted(set(seen))


if __name__ == "__main__":
    for d in sys.argv[1:]:
        for v in sorted(glob.glob(os.path.join(d, "*.mp4"))):
            want, verdict, seen = judge(v)
            print(os.path.basename(d), os.path.basename(v)[:-4], verdict, seen or "", flush=True)
