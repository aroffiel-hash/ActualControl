"""Find the Cast device at 192.168.1.75, print its status, set volume to 10 %, play a test video on the
default media receiver for 10 s, then stop. Usage: .venv/bin/python tools/cast_probe.py [host]"""
import sys, time
import pychromecast

HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.75"
URL = "http://commondatastorage.googleapis.com/gtv-videos-bucket/sample/BigBuckBunny.mp4"

casts, browser = pychromecast.get_listed_chromecasts(known_hosts=[HOST], timeout=10)
cast = next((c for c in casts if c.cast_info.host == HOST), None)
if not cast:
    pychromecast.discovery.stop_discovery(browser)
    sys.exit(f"no Cast device answered at {HOST}")
cast.wait(timeout=10)
info = cast.cast_info
print(f"device: {info.friendly_name} | model {info.model_name} | {info.manufacturer} | {info.host}:{info.port}")
print("status:", cast.status)
cast.set_volume(0.10)
time.sleep(1)
print("volume now:", round(cast.status.volume_level, 2), "muted:", cast.status.volume_muted)
mc = cast.media_controller
mc.play_media(URL, "video/mp4", title="Big Buck Bunny (test)")
mc.block_until_active(timeout=20)
for _ in range(10):
    time.sleep(1)
    s = mc.status
    print(f"  {s.player_state} t={s.current_time:.1f}s")
mc.stop()
time.sleep(1.5)
cast.quit_app()                     # back to whatever the TV showed before the default receiver
time.sleep(1)
print("after stop:", mc.status.player_state, "| app:", cast.status.display_name)
pychromecast.discovery.stop_discovery(browser)
