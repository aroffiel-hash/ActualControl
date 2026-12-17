#!/bin/sh
# Movie sharing starts by itself when you log in (launch agent com.tvremote.movieshare).
# Double-click this only if it ever needs a restart.
launchctl kickstart -k "gui/$(id -u)/com.tvremote.movieshare" && echo "Movie sharing restarted." || echo "Not loaded: launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.tvremote.movieshare.plist"
sleep 2
