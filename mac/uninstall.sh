#!/bin/bash
# Removes Tender Reader from this Mac, for this user. The Tenders folder is never touched, and uv stays.
set -euo pipefail
. "$(cd "$(dirname "$0")" && pwd)/common.sh"

echo 'Your tender files stay where they are.'
printf 'Also delete the search index and the summaries Claude saved? [y/N] '
read -r answer || answer=n
stop_app
for name in models tessdata tesseract logs service.json window-hidden-once speeds.json service.lock window.lock; do rm -rf "${DATA:?}/$name"; done
case "$answer" in y|Y|yes|Yes|YES) rm -rf "${DATA:?}/index" "$DATA/settings.json" ;; esac
rmdir "$DATA" 2>/dev/null || true
rm -rf "$BUNDLE" "$ROOT"
echo 'Tender Reader is removed. In Claude, remove the extension under Settings > Extensions.'
