# Cataloguing task (from the reviewer): collect everything, don't filter

APPS
1. Apps screen: photograph every page (RIGHT to scroll; also the Apps store page listing installed apps if any) -> docs/photos/apps_<n>.jpg.
2. Transcribe every app name in page order -> docs/apps_raw.md; "?" for unsure.
3. Ids: websocket app_list() if it ever returns; else GET /api/v2/applications/<id> for every id from samsungtvws, ha-samsungtv-smart, homebridge-samsung-tizen and GitHub. Record each 200 as name, id, version, running, visible. No id -> "id unknown", keep the name.
4. Photograph the Smart Hub Home bar fully (LEFT/RIGHT); note pinned apps and order.

MENUS
5. Walk Settings at label level, one photo per screen (docs/photos/menu_<path>.jpg), label tree with key paths in docs/menus_raw.md. Include quick-settings bar tiles (MENU from an app) with values, Support and accessibility shortcut screens. Record every readable current value. Change nothing.

FEATURES
6. docs/features_raw.md: every observed/offered TV feature, one line each, plus every probed key and what it did.

HANDOFF
7. ~/Downloads/tv_catalog.zip (the three .md + photos) and ~/Downloads/tv_catalog.txt (the three concatenated). No secrets. Tell the owner.

## Handling notes
- Black out the Samsung account label (Smart Hub bar, account screens) and device serial/MAC before anything goes into the bundle.
- Earlier listed round report: ~/Downloads/tv_round_<n>.txt (probes a-e, key sequences with pauses, listening test, surprises, changes/blocked).
