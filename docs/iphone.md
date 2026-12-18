# iPhone: lock-screen controls and Shortcuts

Two ways to control the TV without opening the remote page. Neither needs an app or native code.

## A. Lock-screen controls (Media Session)

**Turn it on:** remote page → Settings → "Lock-screen controls". The switch is per browser, so turn it
on in Safari and in the home-screen app separately if you use both. Tap anywhere on the page once
after opening it: iOS only allows sound to start after a tap.

**How it works.** iOS shows the Now Playing card on the lock screen and in Control Center only for a
page that is playing sound. So the page plays a 10-second silent file (`/silence.m4a`) on a loop and
describes the TV to iOS:

| What plays on the TV | Title / subtitle on the card | Artwork | Buttons |
| --- | --- | --- | --- |
| Our Music mode (YouTube, phone, Mac or Jellyfin track) | track · artist · album | Jellyfin cover, YouTube thumbnail or placeholder | play/pause, next, previous, scrubber |
| Movie from the Mac | file name · "Movie from the Mac" | app icon | play/pause, −15 s, +15 s, scrubber |
| Jellyfin app (video or music) | title · series or artist | Jellyfin cover | play/pause, next, previous, scrubber |
| Any other app | app name · "Samsung TV" | app icon | play/pause (KEY_PLAY/KEY_PAUSE), −15 s/+15 s (KEY_REWIND/KEY_FF) |

The phone server works out what plays (`GET /np`, and `np` in the state stream). Each button is
`POST /np/<action>` (`playpause`, `play`, `pause`, `next`, `prev`, `fwd`, `back`, `stop`), sent to
whatever plays. The Shortcuts below use the same endpoints.

**Limits (known before testing):**
- **It takes over the phone's audio.** While it's on, other music on the iPhone stops, and starting
  other music stops the TV card. Turn the switch off to get the phone's own audio back.
- **iOS shows either next/previous or ±15 s, never both.** The page picks per source (see the table).
- **An app's play/pause is a guess.** The TV never says whether an app is paused, so play/pause
  alternates between KEY_PAUSE and KEY_PLAY. If you paused with the physical remote, the first tap
  may do nothing.
- **Seeking by dragging the scrubber is not supported.** Only the buttons work.
- **The card only updates while iOS keeps the page alive.** A playing page usually stays alive in
  the background, but iOS can stop it. Then the card freezes, the buttons do nothing, and reopening
  the page brings it back. How long it lasts is measured below.
- **Jellyfin's card needs the Jellyfin session.** The phone asks the Jellyfin server only while a
  lock screen is listening (it stops 10 minutes after the last sign of one), every 4 s.

**Background survival (round 11):** _to be measured on the owner's iPhone, Safari and home-screen
app. The page logs `hidden`, `visible`, a heartbeat every 30 s, and every state-stream open and
close to `~/tv/lockscreen.log` on the phone (also `GET /np/log`). The survival time is the gap
between `hidden` and the last heartbeat before the beats stop._

## B. Shortcuts

`make_shortcuts.py` builds and signs the set into `shortcuts/` (17 files, each with its own icon and
colour). Re-run it if the phone's address changes, then AirDrop the files to the iPhone and add them.

| Shortcut | Does | Endpoint |
| --- | --- | --- |
| TV play⁄pause | play/pause on whatever plays | `/np/playpause` |
| TV +15 s / TV −15 s | skip 15 s (music, movie, Jellyfin, app) | `/np/fwd`, `/np/back` |
| TV next | next track (music, Jellyfin) | `/np/next` |
| TV mute | mute on/off | `/toggle/mute` |
| TV volume up / down, TV on / off, TV movie / night / sports, TV YouTube / Netflix | as before | |
| TV cast, Play on TV, Type on TV | share sheet and typing, as before | |

"TV play⁄pause" uses a fraction slash, because a file name can't hold "/". Siri hears it as
"TV play pause".

### Placing them

**Control Center (iOS 18 or later).** Open Control Center → long-press an empty spot → Add a
Control → search "Shortcuts" → choose the **Shortcut** control → pick the shortcut. Add one control
per shortcut (play/pause, +15 s, −15 s, next, mute fit on one row).

**The two lock-screen corner buttons (iOS 18 or later).** Long-press the lock screen → Customize →
Lock Screen → tap the minus on the flashlight or camera button → tap the empty spot → choose
**Shortcut** → pick e.g. "TV play⁄pause" and "TV mute". A long press on the button runs it.

**Lock-screen widgets.** Long-press the lock screen → Customize → Lock Screen → tap the widget row →
look for Shortcuts. If your iOS version doesn't offer a Shortcuts widget there, use the corner
buttons and Control Center instead. The lock-screen Now Playing card from part A does the same
job without a widget.

**Home screen.** Long-press the home screen → Edit → Add Widget → Shortcuts. It holds 1, 4 or 8
shortcuts.

Shortcuts run only on the home Wi-Fi: they talk to the phone server at its LAN address.
