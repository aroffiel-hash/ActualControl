# Standing rules (and why)

1. **The camera is build-time only.** The phone's camera checks screens while we build and prove routines; the
   running server never imports tools/eyes.py. Why: a runtime that needs a camera pointed at the TV is fragile.
2. **Never send KEY_HOME in a routine.** Why: Home opens the Smart Hub bar, and RETURN never closes it (round 1, c).
3. **No KEY_ENTER without a passing photo check** while building or testing (the OK gate, tools/eyes.py). Why: an OK
   on the wrong screen can change a setting, start a purchase or accept an agreement.
4. **Deploy verifies the running version.** tools/deploy.sh compares hashes of the files the phone is running.
   Why: "deployed" once meant "copied" while an old process kept running.
5. **No AI model or API key in the runtime app.** Why: one user on a LAN; nothing should depend on an outside
   service or a key that can leak.
6. **Menu routines close by switching apps.** Launching a different app over REST closes Settings; relaunching the
   same app does not (round 1, d). Since 17 Dec the switch-to app is our own (TvRmtBase1.Base, black screen); if it
   is missing, another streaming app is used. Then the original app is launched again.
7. **Status says "sent, unverified"** when nothing confirmed the result (sound mode, sleep timer). Why: no false
   success.
8. **TV settings change only with the owner's explicit OK.** Why: his TV, his settings; nothing is accepted, signed
   in to or bought by the tools.
9. **Never print secrets** (TV token, SSH keys, certificates, DUID, serial). Why: they end up in logs and chats.
10. **Reuse the saved token; never re-pair.** The TV-side client names (`TV Remote`, `PhoneTvRemote`) stay as they
    are for that reason, even after the rename to ActualControl.
11. **Keep one persistent TV socket.** Why: each new connection is slow and can pop the TV's allow prompt.
12. **Never relabel an unreadable frame as pass by moving a threshold.** Why: the gate is only worth its strictness.
13. **No photos with account names in the repo.** Probe photos stay in docs/photos/_raw (ignored); the curated set is
    OCR-checked.
14. **Stop only processes you started.** The other sshd (pid 13600 at the time) and Tailscale belong to another
    project.
15. **Git: everything on main, no branches.** Commit after each completed step. At the end of every work session (and
    at least once a day in a long one): write the devlog entry, `git push`, and confirm `git status` is clean and
    `git diff origin/main` is empty before saying "done". `tools/sync.sh` does commit + push + check by hand anytime.
    Why: one owner, one line of history, and GitHub always holds the latest work.
16. **Fire TV: never send BACK or HOME while VLC is playing (or paused on a film) unless the owner asks.** Seek
    with MEDIA_REWIND / MEDIA_FAST_FORWARD; stop through fire_play's q (or with the owner's OK). Why: on
    2026-12-21 a BACK sent while testing closed VLC mid-film, and HOME would do the same.
