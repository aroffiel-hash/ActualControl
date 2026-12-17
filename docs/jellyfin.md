# Jellyfin on the TV

The official Jellyfin Tizen app, built from source on the Mac and installed with our own certificate (Developer mode,
like tv-app/). App id **AprZAARz4r.Jellyfin** (package AprZAARz4r). Server: the owner's, URL and login in the phone's
config.json under "jellyfin" (never in the repo). The owner signs in on the TV once; the app keeps the login.

## Build and install (round 9: jellyfin-web v10.11.11 for server 10.11.11, jellyfin-tizen master 31408c1)

The web client must match the server's version: read it from `http://<server>/System/Info/Public` ("Version").
jellyfin-tizen has no release tags; use its master.

```sh
W=$(mktemp -d); cd $W
git clone --depth 1 -b v10.11.11 https://github.com/jellyfin/jellyfin-web     # tag = server version
git clone --depth 1 https://github.com/jellyfin/jellyfin-tizen
cd jellyfin-web && npx -y npm@10 ci --no-audit && USE_SYSTEM_FONTS=1 npx -y npm@10 run build:production
cd ../jellyfin-tizen && JELLYFIN_WEB_DIR=../jellyfin-web/dist npx -y npm@10 ci --no-audit
# `tizen build-web` fails in our CLI install (missing org.tizen.web.common.WebConstant); it only copies files, so:
mkdir .buildResult && cp -R config.xml icon.png index.html tizen.js LICENSE www .buildResult/
~/ActualControl/tools/tvapp_install.sh "$PWD/.buildResult" AprZAARz4r      # TV on, Developer mode on
```

Notes: jellyfin-web 10.11 refuses npm 11 (engines: npm < 11), hence `npx npm@10`. Node 26 works. The build takes
about 3 minutes; the app is 33 MB. Reinstalling over the old version keeps the app's login.

## Updating when Jellyfin releases a new version

1. Update the server first (the owner's Windows machine). Read its new version from /System/Info/Public.
2. Run the block above with that version as the jellyfin-web tag (e.g. v10.11.12) and the current jellyfin-tizen master.
3. Launch from the remote's Jellyfin tile; check the version under Settings > About on the TV.
The app id stays the same, so the tile, idle-off and switch rules need nothing.

## How the remote treats it

- Tile "Jellyfin" in the app grid (config.json "apps"; also apps.default.json for a fresh phone).
- The TV's REST status never reports a sideloaded app as visible or running. So when the server launches it, it
  counts as the app in front ("launched by us") until another known app is seen, our TV app says hello, or the TV
  goes off. Idle-off then treats it as an app on screen (4 h rule); leaving a scene and the menu routines bring it
  back by launching it. Nothing confirms that it really came back: unverified by nature.
- Switching away stops playback: Jellyfin restarts at its home screen when it comes back (round 9, after sign-in).
  The server keeps the resume point, so "Continuar viendo" picks it up.
- Jellyfin opened with the TV's own remote or Smart Hub is not seen at all (no tile launch): idle-off sees "no known
  app on screen", which with apps_complete off is the same 4 h rule.
