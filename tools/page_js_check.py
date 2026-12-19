"""Parse every inline <script> of the remote page with node --check. Exit 1 on a syntax error.
Usage: page_js_check.py [URL]  (default: render the page from server.py here, before it ships)."""
import os, re, subprocess, sys, tempfile, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if len(sys.argv) > 1:
    page = urllib.request.urlopen(sys.argv[1], timeout=10).read().decode()
else:
    sys.path.insert(0, os.path.dirname(HERE))
    import server
    page = server.render_page()
bad = 0
for i, js in enumerate(re.findall(r"<script[^>]*>(.*?)</script>", page, re.S)):
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(js)
    r = subprocess.run(["node", "--check", f.name], capture_output=True, text=True)
    os.unlink(f.name)
    if r.returncode:
        bad += 1
        print(f"script {i}: " + "\n".join(r.stderr.strip().splitlines()[:6]))
print("page js ok" if not bad else f"page js: {bad} broken script(s)")
sys.exit(1 if bad else 0)
