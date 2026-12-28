#!/bin/bash
# Installs or updates Tender Reader on a Mac with an Apple chip, for this user only. STILL IN TESTING.
# Needs no administrator rights and no Homebrew. Run it again to update or repair:
#
#     bash mac/install.sh
set -euo pipefail

SOURCE=$(cd "$(dirname "$0")/.." && pwd)
. "$SOURCE/mac/common.sh"
UV_URL=https://github.com/astral-sh/uv/releases/download/0.11.32/uv-aarch64-apple-darwin.tar.gz
UV_HASH=ed336d0ba49db8ef89b2b41fffa372ce63bd032f22a56f001c265891aec32829
MAMBA_URL=https://conda.anaconda.org/conda-forge/osx-arm64/micromamba-2.10.0-1.tar.bz2
MAMBA_HASH=9288bb5412a65b1f71ee0651292750fe53c91bd49561707a5d4d164d6afdeb6f

step() { printf '\n== %s\n' "$1"; }
fail() { printf '\nNot installed: %s\nIt is safe to run this again.\n' "$1" >&2; exit 1; }
fetch() {  # URL HASH FILE
    curl -fsSL --retry 3 -o "$3" "$1" || fail "$(basename "$1") could not be downloaded."
    [ "$(shasum -a 256 "$3" | cut -d' ' -f1)" = "$2" ] || fail "$(basename "$1") is not the expected file. Nothing from it was run."
}

TEMP=$(mktemp -d); trap 'rm -rf "$TEMP"' EXIT

step 'Checking this Mac'
[ "$(uname -s)" = Darwin ] || fail 'this script is for Macs. On Windows, use install.ps1.'
[ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] || fail 'it needs a Mac with an Apple chip (M1 or later).'
[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 15 ] || fail 'it needs macOS 15 or later.'
[ "$(df -k "$HOME" | awk 'NR==2 {print $4}')" -ge 7340032 ] || fail 'it needs 7 GB of free space.'
[ -f "$SOURCE/uv.lock" ] || fail 'files are missing. Extract the whole zip file first.'
echo 'The Mac version is still in testing. Please report what does not work.'
stop_app

step 'uv, which installs the Python parts'
UV=$(command -v uv || true)
[ -z "$UV" ] && [ -x "$HOME/.local/bin/uv" ] && UV="$HOME/.local/bin/uv"
if [ -z "$UV" ]; then
    fetch "$UV_URL" "$UV_HASH" "$TEMP/uv.tar.gz"
    mkdir -p "$HOME/.local/bin"
    tar -xzf "$TEMP/uv.tar.gz" -C "$HOME/.local/bin" --strip-components 1
    UV="$HOME/.local/bin/uv"
fi
"$UV" --version

step 'Tender Reader (the first time takes some minutes)'
mkdir -p "$APP" "$DATA"
for name in src scripts connector; do
    # Only code is replaced. The .venv folders stay, which makes an update quick.
    mkdir -p "$APP/$name"
    find "$APP/$name" -mindepth 1 -maxdepth 1 ! -name .venv -exec rm -rf {} +
    find "$SOURCE/$name" -mindepth 1 -maxdepth 1 ! -name .venv ! -name __pycache__ -exec cp -R {} "$APP/$name/" \;
done
cp "$SOURCE/pyproject.toml" "$SOURCE/uv.lock" "$SOURCE/README.md" "$SOURCE/LICENSE" "$APP/"
cp "$SOURCE/mac/common.sh" "$SOURCE/mac/uninstall.sh" "$ROOT/"
# uv brings its own Python 3.12, so nothing depends on one the user may remove.
"$UV" sync --frozen --no-dev --managed-python --no-editable --reinstall-package tender-reader --directory "$APP" || fail 'the Python packages could not be installed.'
"$UV" sync --frozen --no-dev --managed-python --directory "$APP/connector" || fail 'the connector could not be installed.'

step 'Tesseract, which reads scanned pages'
if [ -x "$DATA/tesseract/bin/tesseract" ] || [ -x /opt/homebrew/bin/tesseract ]; then
    echo 'Tesseract is already installed.'
else
    # A fixed list of packages, each with its checksum, in a folder of their own.
    fetch "$MAMBA_URL" "$MAMBA_HASH" "$TEMP/mamba.tar.bz2"
    tar -xjf "$TEMP/mamba.tar.bz2" -C "$TEMP" bin/micromamba
    rm -rf "$DATA/tesseract"
    MAMBA_ROOT_PREFIX="$TEMP/mamba" "$TEMP/bin/micromamba" create -y -q --no-rc -p "$DATA/tesseract" --file "$SOURCE/mac/tesseract.txt" \
        || { rm -rf "$DATA/tesseract"; fail 'Tesseract could not be installed.'; }
fi

step 'Models, about 1.3 GB the first time'
"$EXE" download-models || fail 'the models could not be downloaded.'
"$APP/.venv/bin/python" "$APP/scripts/pack_connector.py"

rm -rf "$BUNDLE"
mkdir -p "$BUNDLE/Contents/MacOS" "$BUNDLE/Contents/Resources"
cat > "$BUNDLE/Contents/MacOS/TenderReader" <<'X'
#!/bin/bash
export PYTHONUTF8=1 LANG=en_US.UTF-8
exec "$HOME/.local/lib/TenderReader/app/.venv/bin/tender-reader-window"
X
chmod +x "$BUNDLE/Contents/MacOS/TenderReader"
cat > "$BUNDLE/Contents/Info.plist" <<'X'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Tender Reader</string>
<key>CFBundleIdentifier</key><string>io.github.husseinrasheed.tender-reader</string>
<key>CFBundleExecutable</key><string>TenderReader</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>0.1.0</string>
<key>CFBundleIconFile</key><string>icon</string>
<key>LSMinimumSystemVersion</key><string>15.0</string>
<key>LSArchitecturePriority</key><array><string>arm64</string></array>
<key>LSRequiresNativeExecution</key><true/>
<key>NSDesktopFolderUsageDescription</key><string>Tender Reader reads the Tenders folder on your Desktop.</string>
</dict></plist>
X
# Without the picture the app only has a plain icon.
sips -s format icns "$APP/src/tender_reader/icon.ico" --out "$BUNDLE/Contents/Resources/icon.icns" >/dev/null 2>&1 || true

step 'Trying it out'
works=0; "$EXE" check || works=1
echo
if [ $works = 0 ]; then echo 'Tender Reader is installed.'
else echo 'Tender Reader is installed, but a check above failed. Please report the lines above.'; fi
cat <<X

1. Open "Tender Reader" from the Applications folder in your home folder:
     open "$BUNDLE"
   When macOS asks about the Desktop folder, choose Allow.
2. Put each tender in its own folder, inside the Tenders folder on your Desktop.
3. Claude Desktop: quit it, start it again, then open this file with it:
     $APP/dist/tender-reader.mcpb
   Claude Code: run this once:
     claude mcp add --scope user tender-reader -- "$UV" run --directory "$APP/connector" --frozen server.py

User guide, in English and Arabic: $APP/src/tender_reader/guide.pdf
To remove it: bash "$ROOT/uninstall.sh"
X
exit $works
