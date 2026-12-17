#!/bin/sh
# Movie sharing starts by itself when you log in (launch agent com.actualcontrol.movieshare).
# Double-click this only if it ever needs a restart.
launchctl kickstart -k "gui/$(id -u)/com.actualcontrol.movieshare" && echo "Movie sharing restarted." || echo "Not loaded: launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.actualcontrol.movieshare.plist"
sleep 2
