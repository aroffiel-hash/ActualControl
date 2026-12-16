# Features seen or offered (one per line)
- Power on by Wake-on-LAN; power off and state over REST :8001.
- App launch by id over REST; launching a different app closes Settings and the Smart Hub bar.
- Remote keys over websocket :8002 (write only: no events, app list request never answers).
- Absolute volume and mute over UPnP :9197 (SetVolume also unmutes).
- DLNA media playback from the LAN (movies from the Mac).
- YouTube over DIAL :8080 (open video, close app).
- Apple AirPlay (listed under General).
- Picture modes: Dinámico, Estándar, Natural, Película, FILMMAKER.
- Sound modes: Estándar, Sonido adaptable, Amplificar.
- Sleep timer (off/30/60/120/180) from KEY_SLEEP.
- Subtitles toggle, game mode, e-Manual, device care, software update, remote support.
- Sources: TV, PC on TV; Samsung TV Plus and TV en vivo (Aire).
- Voice guide, video description, high contrast, picture off, zoom (Accesibilidad).
- Power saving: minimum brightness, motion lighting, screen protector, auto power off.

# Keys probed and what they did
- KEY_MENU: from an app, opens the full Settings window (no quick bar).
- KEY_HOME: opens the Smart Hub bar over the app (not used by any routine).
- KEY_UP/DOWN/LEFT/RIGHT: move focus; LEFT past the start of the bar reaches Config. and Origen.
- KEY_ENTER: selects; only sent after a photo check.
- KEY_RETURN: from the sound list, 1 = panel row, 2 = sidebar, 3 = Smart Hub bar, 4+ nothing.
- KEY_PMODE: opens the picture mode list.
- KEY_SLEEP: opens the sleep timer list (RETURN does not close it).
- KEY_VOLUP/VOLDOWN/MUTE: volume and mute.
- KEY_PLAY/PAUSE/STOP and seek keys: playback in apps and DLNA.
