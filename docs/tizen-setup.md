# Tizen tooling on the Mac (Phase 6)

Installed 16 Dec 2026 from download.tizen.org (Tizen Studio 6.1 web CLI installer, license accepted for the
install), into `~/tizen-studio`, data in `~/tizen-studio-data`. Mac is Apple Silicon; Rosetta is running.
Packages added with package-manager-cli: `TV-SAMSUNG-Public` (TV Extensions 10.0) and `cert-add-on`.

## PATH
Add to your shell profile (zsh):

    export PATH="$HOME/tizen-studio/tools/ide/bin:$HOME/tizen-studio/tools:$HOME/tizen-studio/package-manager:$PATH"

The package manager wants Java 8. The installer's JDK ends up in `~/.package-manager/jdk` after the first run,
and the system Java 17 fails with `NoClassDefFoundError: javax/xml/bind/JAXBException`. Run it as

    PATH="$HOME/.package-manager/jdk/Contents/Home/bin:$PATH" package-manager-cli.bin install --accept-license <pkg>

(`show-pkgs` lists packages.) The first `install` ran an unrelated update of the Web CLI packages, failed
(`Cannot install updates`) and moved the JDK; the retry with Java 8 on PATH worked.

## The TV
- Developer mode: Apps > 1-2-3-4-5 > On, Host PC IP = the Mac (192.168.1.137), Aceptar, then a real restart
  (hold the physical remote's power button 2 s, or unplug 10 s). `POST /reboot` only gives standby.
  Check: `GET http://192.168.1.84:8001/api/v2/` shows developerMode "1" and developerIP "192.168.1.137".
- `sdb connect 192.168.1.84:26101`, `sdb devices` (UN50AU7000FXZX), `sdb -s 192.168.1.84:26101 capability`:
  profile tv, platform 6.0, armv7, secure_protocol enabled.
- The TV must be On for any sdb step (docs/power.md).
- Photos for any dialog: tools/eyes.py works over Wi-Fi now; the Developer mode dialog has its own ENTER check.

## Private files (never in the repo)
`~/.tizen-private/` (mode 700): `tv_duid.txt` (the TV's DUID, read with `sdb shell 0 getduid`; `sdb capability`
has no DUID on this set), `tv_capability.txt`, `author_pass` (password of the author certificate),
`certs/tvremote_author.p12` (author certificate, made with `tizen certificate`, no Samsung account needed).

## Certificate: where it stops
A Samsung TV distributor certificate needs the owner's Samsung account, signed in through the browser window of
Certificate Manager, and it must include the TV's DUID. Nothing here asks for or stores those credentials.
Steps for the owner: open Certificate Manager (`~/tizen-studio/tools/certificate-manager`), New certificate >
Samsung > TV > Distributor, sign in when the browser opens, add the device DUID from `~/.tizen-private/tv_duid.txt`
when asked (or let it read the connected TV), keep the files under `~/.tizen-private/`.
