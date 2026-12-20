#!/bin/sh
# Copy rooms/web into a checkout of the GitHub Pages repository and stamp every local
# script and stylesheet reference with ?v=<commit>, so that a browser never mixes a new
# page with scripts it cached before the deploy (Pages caches files for ten minutes).
# Usage: rooms/tools/deploy_pages.sh /path/to/pages-checkout
# It only writes files. Commit and push the Pages checkout yourself.
set -eu
[ $# -eq 1 ] || { echo "usage: $0 /path/to/pages-checkout" >&2; exit 2; }
DEST=$1
HERE=$(cd "$(dirname "$0")/.." && pwd)
[ -d "$DEST/.git" ] || { echo "not a git checkout: $DEST" >&2; exit 2; }
V=$(git -C "$HERE" rev-parse --short HEAD)
rsync -a --exclude DESIGN_NOTES.md "$HERE/web/" "$DEST/"
for f in "$DEST"/*.html; do
  # src="js/x.js", src="config.js", href="styles.css" -> the same with ?v=<commit>
  sed -E -i.bak "s#(src|href)=\"((js/)?[A-Za-z0-9_.-]+\.(js|css))(\?v=[A-Za-z0-9]+)?\"#\1=\"\2?v=$V\"#g" "$f"
  rm -f "$f.bak"
done
LEFT=$(grep -E -c '(src|href)="(js/)?[A-Za-z0-9_.-]+\.(js|css)"' "$DEST"/*.html | awk -F: '{s+=$2} END {print s}')
echo "stamped with v=$V; unstamped local references left: $LEFT"
[ "$LEFT" = "0" ]
