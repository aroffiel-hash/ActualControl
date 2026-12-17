#!/bin/sh
# Save everything to GitHub: commit any change on main with a timestamped message, push, and show it is in sync.
# Run by hand anytime: tools/sync.sh
cd "$(dirname "$0")/.." || exit 1
branch=$(git rev-parse --abbrev-ref HEAD)
[ "$branch" = main ] || { echo "Not on main (on $branch). Everything lives on main; switch first: git checkout main"; exit 1; }
git add -A
if git diff --cached --quiet; then echo "Nothing to commit."
else git commit -q -m "sync $(date '+%Y-%m-%d %H:%M')" && echo "Committed: $(git log -1 --format='%h %s')"; fi
git push -q origin main || { echo "Push failed."; exit 1; }
git fetch -q origin
if [ -z "$(git status --porcelain)" ] && git diff --quiet origin/main; then echo "In sync with GitHub ($(git rev-parse --short HEAD))."
else echo "NOT in sync: check git status"; exit 1; fi
