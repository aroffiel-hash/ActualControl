"""Build and sign the Siri shortcuts that call the TV server. Re-run if the server address changes."""
import os, plistlib, subprocess, uuid

BASE = "http://192.168.1.81:8765"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shortcuts")


def action(kind, **params):
    return {"WFWorkflowActionIdentifier": "is.workflow.actions." + kind, "WFWorkflowActionParameters": params}


def post(path, body_from=None):
    params = {"WFURL": BASE + path, "WFHTTPMethod": "POST"}
    if body_from:
        params["WFHTTPBodyType"] = "File"
        params["WFRequestVariable"] = {"WFSerializationType": "WFTextTokenAttachment", "Value": {
            "Type": "ActionOutput", "OutputUUID": body_from[0], "OutputName": body_from[1]}}
    return action("downloadurl", **params)


# Icon colours (WFWorkflowIconStartColor) and glyphs (code points in macOS's
# VoiceShortcutClient.framework/Resources/WorkflowGlyphs.ttf, checked against a rendered sheet in round 11).
RED, ORANGE, GREEN, TEAL, LBLUE, BLUE, DBLUE, PURPLE, GRAY = (4282601983, 4271458815, 4292093695, 431817727, 1440408063,
                                                               463140863, 946986751, 3679049983, 2846468607)
G = {"playpause": 59699, "fwd": 59695, "back": 59704, "next": 59705, "speaker": 59502, "power": 59702, "up": 59707,
     "down": 59692, "clapper": 59787, "moon": 59782, "ball": 59852, "youtube": 59578, "tv": 59851, "keyboard": 59494}


def save(name, actions, share=False, icon=(BLUE, "tv")):
    wf = {"WFWorkflowClientVersion": "1200", "WFWorkflowMinimumClientVersion": 900,
          "WFWorkflowIcon": {"WFWorkflowIconStartColor": icon[0], "WFWorkflowIconGlyphNumber": G[icon[1]]},
          "WFWorkflowTypes": ["ActionExtension"] if share else [],
          "WFWorkflowInputContentItemClasses": ["WFURLContentItem", "WFStringContentItem"] if share else [],
          "WFWorkflowImportQuestions": [], "WFWorkflowActions": actions}
    raw = os.path.join(OUT, name + ".unsigned.shortcut")
    with open(raw, "wb") as f:
        plistlib.dump(wf, f, fmt=plistlib.FMT_BINARY)
    r = subprocess.run(["shortcuts", "sign", "--mode", "anyone", "--input", raw,
                        "--output", os.path.join(OUT, name + ".shortcut")], capture_output=True, text=True)
    os.remove(raw)
    ok = os.path.exists(os.path.join(OUT, name + ".shortcut"))
    print(("signed  " if ok else "FAILED  ") + name + ("" if ok else " " + r.stderr[-200:]))


for name, path, icon in [
        ("TV mute", "/toggle/mute", (TEAL, "speaker")), ("TV volume up", "/key/KEY_VOLUP", (TEAL, "up")),
        ("TV volume down", "/key/KEY_VOLDOWN", (TEAL, "down")), ("TV on", "/power/on", (GREEN, "power")),
        ("TV off", "/power/off", (RED, "power")), ("TV movie", "/preset/movie?bg=1", (PURPLE, "clapper")),
        ("TV night", "/preset/night?bg=1", (DBLUE, "moon")), ("TV sports", "/preset/sports?bg=1", (ORANGE, "ball")),
        ("TV YouTube", "/app/youtube", (RED, "youtube")), ("TV Netflix", "/app/netflix", (RED, "tv")),
        # round 11: transport for whatever plays (our music, a Mac movie, Jellyfin, or the app's own player).
        # "⁄" is a fraction slash: a file name cannot hold "/"
        ("TV play⁄pause", "/np/playpause", (GREEN, "playpause")), ("TV +15 s", "/np/fwd", (BLUE, "fwd")),
        ("TV −15 s", "/np/back", (BLUE, "back")), ("TV next", "/np/next", (BLUE, "next"))]:
    save(name, [post(path)], icon=icon)

# Share sheet: any app > Share > TV cast (any link, answered at once)
uid = str(uuid.uuid4()).upper()
save("TV cast", [action("gettext", UUID=uid, WFTextActionText={
    "WFSerializationType": "WFTextTokenString",
    "Value": {"string": "￼", "attachmentsByRange": {"{0, 1}": {"Type": "ExtensionInput"}}}}),
    post("/cast?bg=1", (uid, "Text"))], share=True, icon=(LBLUE, "tv"))

# Share sheet: YouTube app > Share > Play on TV (opens it in the TV's YouTube app instead)
uid = str(uuid.uuid4()).upper()
save("Play on TV", [action("gettext", UUID=uid, WFTextActionText={
    "WFSerializationType": "WFTextTokenString",
    "Value": {"string": "￼", "attachmentsByRange": {"{0, 1}": {"Type": "ExtensionInput"}}}}),
    post("/youtube", (uid, "Text"))], share=True, icon=(RED, "youtube"))

uid = str(uuid.uuid4()).upper()
save("Type on TV", [action("ask", UUID=uid, WFAskActionPrompt="What should I type on the TV?"),
                    post("/text", (uid, "Provided Input"))], icon=(GRAY, "keyboard"))
