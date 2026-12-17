# UI tasks from the reviewer (do after the speed work)

CSS + small JS on the existing page unless marked [server]. No framework, no build step. Keep anything not listed as it is.

1. Status card by state. TV off/standby: large "Turn on", smaller "On + mute", and the app it will open. TV on: "Power off" (keep confirm), no Wake buttons.
2. "Now on" line: only "Now on: <app>" or "Home screen". "Running in background" becomes a small dot on app tiles. No truncation.
3. Volume: when cap_now < 100, show it next to the number ("24 · max 30 tonight"). Big number becomes a vertical drag target once server-side hold/repeat exists.
4. Movie titles: parse scene name once (title, year, resolution, audio): "Paper Tiger (2026)" + subline "1080p · DDP5.1 · English SDH". No file name in now-playing; show elapsed / total, remaining, "ends at HH:MM".
5. Movie idle: Mac not sharing -> only "Mac not sharing. Is it awake? Run Restart Movie Sharing on it." Nothing playing -> transport row hidden.
6. Send to TV: [server] text box only between ms.remote.imeStart and imeEnd. "Paste & play" on YouTube field (navigator.clipboard.readText on tap), fall back to field + Play.
7. Presets: one-line subtitle from dry-run endpoint ("Película · Adaptable · vol 25 · Netflix"). [server] track last mode set; chip + green ring on active preset.
8. Timers: running choice looks selected; "Off"/"End" clearly the way out; countdown stays.
9. Remote: trackpad pane above d-pad. Swipe = arrow (repeat while held), tap = OK, two-finger tap = Back, long-press = Home. Pointer events, touch-action none on pane only.
10. iOS: apple-touch-icon 180x180, status-bar-style black-translucent, keep touch-action manipulation on buttons.
11. Errors: failed preset / TV unreachable -> persistent toast until tapped. Footer health: three dots (server, TV, Mac) + last action and latency, fed by SSE state.
12. Sticky bottom bar (safe-area): VOL- / Mute / VOL+ and Back / OK / Home; while a movie plays, -30s / Pause / +30s / Stop instead of Back/OK/Home. Timers = one card, two segmented rows; Presets likewise; drop their extra section labels. Card padding 12px, section gap 10px.
13. Section order: Status, Apps, Presets, Movies, Timers, Send to TV, More.
14. Colors: blue primary; green current/active (app ring, preset, timer); red anything that turns the TV off (Power, Goodnight: purple -> Power pill's muted red); grey rest. Brighten .acc one step; 1px #ffffff14 card border.
15. Type: tabular-nums on volume, timers, movie times. Section labels 13px, +0.2px tracking, one step brighter. Base font -apple-system-body, 16px minimum. Movie title 16px/600 + 13px dim subline.

Layout stays (except 12-13), as do colors (except 14) and type (except 15).

Acceptance: screenshot each state (TV off, TV on with YouTube, movie playing, Mac not sharing, preset running, error) and compare with the current screenshot.
