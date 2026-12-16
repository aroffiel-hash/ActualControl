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


def save(name, actions, share=False):
    wf = {"WFWorkflowClientVersion": "1200", "WFWorkflowMinimumClientVersion": 900,
          "WFWorkflowIcon": {"WFWorkflowIconStartColor": 463140863, "WFWorkflowIconGlyphNumber": 59511},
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


for name, path in [("TV mute", "/toggle/mute"), ("TV volume up", "/key/KEY_VOLUP"),
                   ("TV volume down", "/key/KEY_VOLDOWN"), ("TV on", "/power/on"), ("TV off", "/power/off"),
                   ("TV movie", "/preset/movie?bg=1"), ("TV night", "/preset/night?bg=1"),
                   ("TV sports", "/preset/sports?bg=1"), ("TV YouTube", "/app/youtube"),
                   ("TV Netflix", "/app/netflix")]:
    save(name, [post(path)])

# Share sheet: any app > Share > TV cast (any link, answered at once)
uid = str(uuid.uuid4()).upper()
save("TV cast", [action("gettext", UUID=uid, WFTextActionText={
    "WFSerializationType": "WFTextTokenString",
    "Value": {"string": "￼", "attachmentsByRange": {"{0, 1}": {"Type": "ExtensionInput"}}}}),
    post("/cast?bg=1", (uid, "Text"))], share=True)

# Share sheet: YouTube app > Share > Play on TV (opens it in the TV's YouTube app instead)
uid = str(uuid.uuid4()).upper()
save("Play on TV", [action("gettext", UUID=uid, WFTextActionText={
    "WFSerializationType": "WFTextTokenString",
    "Value": {"string": "￼", "attachmentsByRange": {"{0, 1}": {"Type": "ExtensionInput"}}}}),
    post("/youtube", (uid, "Text"))], share=True)

uid = str(uuid.uuid4()).upper()
save("Type on TV", [action("ask", UUID=uid, WFAskActionPrompt="What should I type on the TV?"),
                    post("/text", (uid, "Provided Input"))])
