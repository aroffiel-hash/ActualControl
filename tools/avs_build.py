#!/usr/bin/env python3
"""BUILD-TIME ONLY. Turn avs-file-decoder (MIT) JSON into presets webvs 3.0.0 (MIT) can load, and sort them.

avs-file-decoder 3.x writes a newer schema than webvs 3.0.0 reads (2018). This maps the differences:
type names, option keys, blend-mode spellings, the DynamicMovement code key, Convolution kernels, image files.
Then each preset is classed:
  ok       every enabled effect is one webvs has (comments, Custom BPM and Set Render Mode set aside; Set Render
           Mode is folded into the scopes after it: blend and line width)
  missing  uses effects webvs lacks (listed by effect)
  image    needs a picture file that is not in the folder or in webvs's built-in pack

Usage: avs_build.py JSON_DIR AVS_DIR WEBVS_RES_DIR OUT_DIR [--allow Movement,Blur,FastBrightness,Bump,Water]
Writes OUT_DIR/report.json and, for every ok preset, OUT_DIR/presets/<id>.json plus the images it uses in OUT_DIR/res/.
"""
import json, os, re, sys, shutil, collections, unicodedata

WEBVS = {"EffectList", "ClearScreen", "MovingParticle", "Picture", "SuperScope", "Texer", "ChannelShift", "ColorClip",
         "ColorMap", "Convolution", "DynamicMovement", "FadeOut", "Invert", "Mirror", "Mosaic", "UniqueTone",
         "BufferSave", "GlobalVar"}
SET_ASIDE = {"Comment", "CustomBPM", "SetRenderMode"}
# Round 8: effects webvs lacks that tv-app/scenes/music/avs.js registers itself (counted only when allowed)
OURS = {"FastBrightness", "Bump", "Water"}
# Round 8 unit fixes: the converter keeps AVS slider units. FadeOut speed is 0..92 (per-frame step of n/255), which
# webvs reads as a 0..1 fraction (and then never fades); it becomes our exact AvsFadeOut. MovingParticle distance
# is 1..32 in AVS (fraction x32 of the screen); webvs wants 0..1.
ALWAYS = {"AvsFadeOut"}
# Movement runs on a coarse grid (cells this many px on the 960x540 canvas: 32 x 18), not per pixel
GRID_PX = 30
RENAME = {"ConvolutionFilter": "Convolution", "TexerII": "Texer", "GlobalVariables": "GlobalVar"}
# blend spellings: converter -> webvs (BlendMode / ELBlendMode). The last four have no webvs equivalent: nearest look.
BLEND = {"REPLACE": "REPLACE", "MAXIMUM": "MAXIMUM", "ADDITIVE": "ADDITIVE", "Additive": "ADDITIVE",
         "FIFTY_FIFTY": "AVERAGE", "50/50": "AVERAGE", "SUB_DEST_SRC": "SUBTRACTIVE1", "SUB_SRC_DEST": "SUBTRACTIVE2",
         "MULTIPLY": "MULTIPLY", "ADJUSTABLE": "ADJUSTABLE", "IGNORE": "IGNORE", "BUFFER": "REPLACE", "DEFAULT": "REPLACE",
         "Replace": "REPLACE", "EVERY_OTHER_LINE": "AVERAGE", "EVERY_OTHER_PIXEL": "AVERAGE", "XOR": "ADDITIVE",
         "MINIMUM": "MULTIPLY"}
APPROX = {"EVERY_OTHER_LINE", "EVERY_OTHER_PIXEL", "XOR", "MINIMUM", "BUFFER"}
CMKEY = {"CHANNEL_SUM_HALF": "(R+G+B)/2", "CHANNEL_SUM_THIRD": "(R+G+B)/3"}
CMCYCLE = {"ONBEAT_RANDOM": "ONBEATRANDOM", "ONBEAT_SEQUENTIAL": "ONBEATSEQUENTIAL"}


def slug(name):
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:60] or "preset"


def clean_code(src):
    """AVS's script reader skips comments, empty statements and stray semicolons; webvs's parser does not."""
    src = re.sub(r"/\*.*?\*/", " ", src, flags=re.S)
    src = re.sub(r"//[^\n]*", " ", src)
    src = re.sub(r"(\d)\.(?![0-9])", r"\1.0", src)       # "3." is a number in AVS
    src = re.sub(r"[ \t]+", "", src)                    # webvs's grammar refuses "( sin( (d"; AVS ignores spaces
    parts = [p.strip() for p in src.replace("\r", "").split(";")]
    return ";\n".join(p for p in parts if p and not p.startswith("\u00a3"))   # "£ text" lines are comments in AVS


def split_top(src, sep=","):
    """Split at commas outside brackets: Movement scripts use "a=1, b=2," where other scripts use ';'."""
    out, depth, cur = [], 0, ""
    for ch in src:
        depth += ch == "("; depth -= ch == ")"
        if ch == sep and depth == 0:
            out.append(cur); cur = ""
        else:
            cur += ch
    return out + [cur]


# Blur as a 3x3 kernel (webvs Convolution, auto-scaled): AVS keeps 3/4, 1/2 or none of the centre pixel
BLUR = {"LIGHT": [0, 1, 0, 1, 12, 1, 0, 1, 0], "MEDIUM": [0, 1, 0, 1, 4, 1, 0, 1, 0], "HEAVY": [0, 1, 0, 1, 0, 1, 0, 1, 0]}


def movement_and_blur(c, notes):
    """Round 7: Movement and Blur written as webvs's own DynamicMovement and Convolution. Returns None to drop.
    Round 8: the Movement map is evaluated on a 32 x 18 grid and interpolated (AVS also uses a fixed map)."""
    if c["type"] == "Blur":
        if c.get("blur") not in BLUR:
            return None
        return {"type": "Convolution", "kernel": BLUR[c["blur"]], "autoScale": True, "edgeMode": "EXTEND", "bias": 0}
    code = (c.get("code") or "").strip()
    if not code:
        if c.get("builtinEffect") in (None, "None"):
            return None
        return c                                         # Slight Fuzzify, Blocky Partial Out: no script, stays unsupported
    code = re.sub(r"\bsw\b", "w", re.sub(r"\bsh\b", "h", code))
    code = ";".join(split_top(code.replace(";", ",")))
    if c.get("sourceMapped"):
        notes.add("Movement source-mapped drawn as a normal (destination) map")
    polar = c.get("coordinates", "POLAR") == "POLAR" or re.search(r"\b[rd]\s*=", code)
    return {"type": "DynamicMovement", "code": {"init": "", "perFrame": "", "onBeat": "", "perPixel": code},
            "coord": "POLAR" if polar else "CARTESIAN", "bFilter": bool(c.get("bilinear", True)), "noGrid": False,
            "gridW": GRID_PX, "gridH": GRID_PX, "_px": True,
            "blend": c.get("output") == "50/50", "compat": True}


def fix(comps, notes, images, allow):
    """Rewrite a component list in place for webvs; returns the effect types still unsupported."""
    out, missing, render = [], set(), {}
    for c in comps:
        t = RENAME.get(c.get("type"), c.get("type"))
        c["type"] = t
        if c.get("enabled") is False:
            continue                                     # switched off in the preset: dropping it changes nothing
        if t in ("Movement", "Blur") and t in allow:
            n = movement_and_blur(c, notes)
            if n is None:
                continue
            if n is not c:
                c.clear(); c.update(n); t = c["type"]
        if t == "SetRenderMode":
            render = {"blend": BLEND.get(c.get("blend"), "REPLACE"), "width": c.get("lineSize", 1)}
            continue
        if t in ("Comment", "CustomBPM"):
            continue
        for k in ("blendMode", "output", "input"):
            if isinstance(c.get(k), str):
                if c[k] in APPROX:
                    notes.add(f"{t} {k} {c[k]} drawn as {BLEND[c[k]]}")
                c[k] = BLEND.get(c[k], c[k])
        code = c.get("code")
        if isinstance(code, dict):                       # the converter keeps "enabled" and "_hidden" beside the code
            if code.get("enabled") is False:             # strings; webvs reads every entry as code
                code = {}
            c["code"] = {k: clean_code(v) for k, v in code.items() if isinstance(v, str)}
        c.pop("_hidden", None)
        if t == "EffectList":
            missing |= fix(c.setdefault("components", []), notes, images, allow)
        elif t == "SuperScope":
            c["channel"] = c.pop("audioChannel", "CENTER"); c["source"] = c.pop("audioSource", "WAVEFORM")
            c.setdefault("blendMode", render.get("blend", "REPLACE")); c.setdefault("thickness", render.get("width", 1))
        elif t == "DynamicMovement":
            code = c.get("code", {})
            if "perPoint" in code:
                code["perPixel"] = code.pop("perPoint")
            c["coord"] = "RECT" if c.get("coord") == "CARTESIAN" else "POLAR"
            c["compat"] = True; c["noGrid"] = False
            # AVS stores the grid as a cell COUNT (0 = its default 16); webvs reads gridW/gridH as cell SIZE in px
            # (so a count of 1 became a cell per pixel, ~500k cells). Convert for the 960 x 540 canvas.
            if not c.pop("_px", False):
                gw, gh = c.get("gridW") or 16, c.get("gridH") or 16
                c["gridW"] = max(8, round(960 / max(1, gw))); c["gridH"] = max(8, round(540 / max(1, gh)))
            if c.get("buffer"):
                notes.add("DynamicMovement source buffer ignored")
        elif t == "Convolution":
            k = c.get("kernel")
            if isinstance(k, dict):
                c["kernel"] = list(k.get("data", []))
            c["autoScale"] = not c.get("scale")
        elif t == "ColorMap":
            c["output"] = c.pop("blendMode", "REPLACE")
            c["key"] = CMKEY.get(c.get("key"), c.get("key")); c["mapCycleMode"] = CMCYCLE.get(c.get("mapCycleMode"), c.get("mapCycleMode"))
        elif t == "ColorClip" and c.get("mode") == "OFF":
            continue
        elif t == "ChannelShift":
            c["channel"] = c.pop("mode", "RGB")
        elif t == "BufferSave":
            c["bufferId"] = "buffer%s" % c.get("bufferId", 1)
        elif t == "Picture":
            c["src"] = c.pop("file", ""); images.add(c["src"])
        elif t == "Texer":
            if not c.get("imageSrc"):
                c.pop("imageSrc", None)                  # empty in the file: webvs's default dot texture
            if c.get("imageSrc"):
                images.add(c["imageSrc"])
            if "code" in c and "perPoint" not in c["code"] and "perPixel" in c["code"]:
                c["code"]["perPoint"] = c["code"].pop("perPixel")
        if t == "FadeOut":
            c["type"] = t = "AvsFadeOut"; c["speed"] = float(c.get("speed", 16))
        elif t == "MovingParticle" and isinstance(c.get("distance"), (int, float)) and c["distance"] > 1:
            c["distance"] = c["distance"] / 32.0
        if t not in WEBVS and t not in ALWAYS and not (t in OURS and t in allow):
            missing.add(t)
        out.append(c)
    comps[:] = out
    return missing


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    allow = set()
    if "--allow" in sys.argv:
        allow = set(sys.argv[sys.argv.index("--allow") + 1].split(","))
        args = [a for a in args if a != sys.argv[sys.argv.index("--allow") + 1]]
    jdir, adir, rdir, odir = args
    have_img = {f.lower(): os.path.join(adir, f) for f in os.listdir(adir) if f.lower().endswith(".bmp")}
    builtin = {f.lower() for f in os.listdir(rdir)}
    os.makedirs(os.path.join(odir, "presets"), exist_ok=True); os.makedirs(os.path.join(odir, "res"), exist_ok=True)
    rep, used = {}, set()
    for f in sorted(os.listdir(jdir)):
        if not f.endswith(".json"):
            continue
        name = f[:-5]
        p = json.load(open(os.path.join(jdir, f)))
        notes, images = set(), set()
        missing = fix(p.setdefault("components", []), notes, images, allow)
        noimg = sorted(i for i in images if i and i.lower() not in have_img and i.lower() not in builtin)
        cls = "missing" if missing else "image" if noimg else "ok"
        sid = slug(name)
        while sid in rep:                                # two files can share a slug ("1970" and "1970!")
            sid = sid + "-2" if not sid[-2:-1] == "-" else sid[:-1] + str(int(sid[-1]) + 1)
        rep[sid] = {"name": name, "class": cls, "missing": sorted(missing), "images": sorted(images), "no_image": noimg,
                    "notes": sorted(notes)}
        if cls == "ok":
            uris = {}
            for i in images:
                if i.lower() in have_img:
                    dst = i.lower().replace(" ", "_")
                    shutil.copy(have_img[i.lower()], os.path.join(odir, "res", dst)); used.add(dst)
                    uris[i] = "music/avs/res/" + dst
            if uris:
                p["resources"] = {"uris": uris}
            p["meta"] = {"name": name}
            json.dump(p, open(os.path.join(odir, "presets", sid + ".json"), "w"), separators=(",", ":"))
    json.dump(rep, open(os.path.join(odir, "report.json"), "w"), indent=1)
    idx = sorted(({"id": k, "name": v["name"]} for k, v in rep.items() if v["class"] == "ok"), key=lambda x: x["name"].lower())
    json.dump(idx, open(os.path.join(odir, "index.json"), "w"), indent=0, ensure_ascii=False)
    c = collections.Counter(r["class"] for r in rep.values())
    print("presets:", len(rep), dict(c), " folder images used:", len(used))


if __name__ == "__main__":
    main()
