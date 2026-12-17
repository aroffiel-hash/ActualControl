# Movie sharing on the Mac

Sharing starts by itself when you log in: launch agent `~/Library/LaunchAgents/com.actualcontrol.movieshare.plist`
(label `com.actualcontrol.movieshare`, RunAtLoad, KeepAlive). It runs `/opt/homebrew/bin/python3 -u
~/ActualControl/movie_share.py` and pipes its output through `tools/logpipe.py` into
`~/Library/Logs/actualcontrol/movie_share.log` (rotates at 5 MB, three old copies). launchd's own messages go to
`launchd.log` in the same folder. No terminal or Claude window has to be open.

- Restart: double-click `Restart Movie Sharing.command`, or `launchctl kickstart -k gui/$(id -u)/com.actualcontrol.movieshare`.
- Stop it: `launchctl bootout gui/$(id -u)/com.actualcontrol.movieshare`. Start it again with
  `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.actualcontrol.movieshare.plist`.
- Keep-awake: only movie_share's own `caffeinate`, while the TV is reading a stream and 15 minutes after.
  Nothing else keeps the Mac awake.

## Lid rule
Playback needs the Mac awake. `caffeinate -i` stops idle sleep, but **closing the lid still sleeps the Mac** (unless
it is on power with an external display). Leave the lid open while a film plays. When the Mac sleeps the remote's
Movies card says the Mac is not sharing; it comes back by itself when the Mac wakes.

## Folder permission (first start only)
macOS asks once whether Python may read the Downloads folder (movies are listed from Downloads and Movies).
Until someone answers, the movie list hangs. Click Allow; if there was no prompt, open System Settings >
Privacy & Security > Files and Folders (or Full Disk Access) and allow `Python` (the Homebrew Python.app).
The permission is tied to the Python path, which Homebrew changes with each version (for example
`.../python@3.15/3.15.2/...`), so it must be granted **once per Python upgrade**. After an upgrade, if the Movies card says
the Mac is not sharing, look for this prompt or re-add Python there, then run Restart Movie Sharing.

## Check after a Mac restart
1. Log in. Wait 30 s. Do not open a terminal.
2. `launchctl print gui/$(id -u)/com.actualcontrol.movieshare | grep -E "state|pid"` shows `state = running`.
3. `curl -s http://127.0.0.1:8767/api/list` lists the films, and the remote's Movies card shows one.
4. `tail ~/Library/Logs/actualcontrol/movie_share.log` ends with "Movie sharing is on".
5. `launchctl kickstart -k gui/$(id -u)/com.actualcontrol.movieshare`, wait 15 s, repeat step 3.
