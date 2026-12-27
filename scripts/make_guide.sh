#!/bin/bash
# Turns docs/guide.html into the PDF that the app opens. Needs Chromium and the Noto fonts.
cd "$(dirname "$0")/.." && /opt/pw-browsers/chromium --headless --no-sandbox --no-pdf-header-footer \
  --print-to-pdf=src/tender_reader/guide.pdf "file://$PWD/docs/guide.html"
