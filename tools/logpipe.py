"""Reads lines on stdin and appends them to a log that rotates at 5 MB (3 old copies kept):
python3 logpipe.py [logfile]. Used by the movie sharing launch agent, because launchd does not rotate."""
import logging, logging.handlers, os, sys

path = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/Library/Logs/actualcontrol/movie_share.log")
os.makedirs(os.path.dirname(path), exist_ok=True)
handler = logging.handlers.RotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=3)
handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%d %b %H:%M:%S"))
log = logging.getLogger("movie_share")
log.addHandler(handler)
log.setLevel(logging.INFO)
for line in sys.stdin:
    log.info(line.rstrip("\n"))
