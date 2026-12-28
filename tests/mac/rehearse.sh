#!/bin/bash
# Rehearse mac/install.sh and mac/uninstall.sh on Linux. Usage: rehearse.sh EMPTY_FOLDER [MODELS_FOLDER]
# It cannot show that the Mac programs themselves work: only the steps around them.
set -u
W=$(realpath "$1"); MODELS=${2:-}; REPO=$(realpath "$(dirname "$0")/../..")
export UV_CACHE_DIR=${UV_CACHE_DIR:-$HOME/.cache/uv} UV_LINK_MODE=hardlink REAL_UV=$(command -v uv) REAL_TAR=$(command -v tar) REAL_CURL=$(command -v curl) REAL_TESSERACT=$(command -v tesseract)
bad=0; ok() { if eval "$2"; then echo "ok    $1"; else echo "FAIL  $1"; bad=1; fi; }
mkdir -p "$W/bin" "$W/source"
fake() { printf '#!/bin/bash\n%s\n' "$2" > "$W/bin/$1"; chmod +x "$W/bin/$1"; }
fake uname 'echo Darwin'; fake sysctl 'echo ${FAKE_ARM:-1}'; fake sw_vers 'echo ${FAKE_MACOS:-15.2}'; fake sips 'exit 1'
fake curl '[ -n "${FAKE_BAD:-}" ] && { while [ "$1" != -o ]; do shift; done; echo changed > "$2"; exit 0; }; echo "$*" >> "$FAKE_LOG"; exec "$REAL_CURL" "$@"'
# The Mac programs are downloaded and checked for real. Then a stand-in takes their place.
fake tar '"$REAL_TAR" "$@" || exit 1
while [ "$1" != -C ]; do shift; done; D=$2
[ -f "$D/uv" ] && { head -c4 "$D/uv" | od -An -tx1 > "$FAKE_LOG.uv"; ln -sf "$REAL_UV" "$D/uv"; }
[ -f "$D/bin/micromamba" ] && { printf "%s\n" "#!/bin/bash" "while [ \$1 != -p ]; do shift; done; mkdir -p \"\$2/bin\"; ln -s \"\$REAL_TESSERACT\" \"\$2/bin/tesseract\"" > "$D/bin/micromamba"; }; exit 0'
(cd "$REPO" && cp -r mac pyproject.toml uv.lock README.md LICENSE src scripts connector "$W/source/"); rm -rf "$W/source/connector/.venv"
run() { env -u TENDER_READER_DATA HOME="$1" FAKE_LOG="$W/log" PATH="$W/bin:/usr/bin:/bin" bash "${@:2}"; }
H="$W/home"; A="$H/.local/lib/TenderReader"; D="$H/.local/share/TenderReader"; mkdir -p "$H/Desktop/Tenders/HARBOR"; echo mine > "$H/Desktop/Tenders/HARBOR/a.txt"

FAKE_ARM=0 run "$W/x" "$W/source/mac/install.sh" > "$W/arm.txt" 2>&1; ok "refuses an Intel Mac" '[ $? != 0 ] && grep -q "Apple chip" "$W/arm.txt"'
FAKE_MACOS=14.7 run "$W/x" "$W/source/mac/install.sh" > "$W/old.txt" 2>&1; ok "refuses macOS 14" 'grep -q "macOS 15 or later" "$W/old.txt"'
mkdir -p "$W/x"; FAKE_BAD=1 run "$W/x" "$W/source/mac/install.sh" > "$W/bad.txt" 2>&1; ok "refuses a changed download" 'grep -q "not the expected file" "$W/bad.txt" && [ ! -e "$W/x/.local/bin/uv" ]'

[ -n "$MODELS" ] && mkdir -p "$D" && cp -al "$MODELS" "$D/models"
run "$H" "$W/source/mac/install.sh" > "$W/first.txt" 2>&1; code=$?
ok "installs, with the self-check" '[ $code = 0 ] && [ $(grep -c "^OK " "$W/first.txt") = 4 ]'
ok "uv for Apple chips was unpacked" 'grep -q "cf fa ed fe" "$W/log.uv"'
ok "app, extension, guide and licence are there" '[ -x "$H/Applications/Tender Reader.app/Contents/MacOS/TenderReader" ] && [ -s "$A/app/dist/tender-reader.mcpb" ] && [ -s "$A/app/src/tender_reader/guide.pdf" ] && [ -s "$A/app/LICENSE" ]'
ok "the app description can be read" 'python3 -c "import plistlib,sys; plistlib.load(open(sys.argv[1], \"rb\"))[\"CFBundleExecutable\"]" "$H/Applications/Tender Reader.app/Contents/Info.plist"'

mkdir -p "$D/index"; echo x > "$D/index/keep.db"; : > "$W/log"; echo old > "$A/app/src/tender_reader/removed.py"
(export HOME="$H"; "$A/app/.venv/bin/tender-reader" folder "$H/Desktop/Tenders" >/dev/null; exec "$A/app/.venv/bin/tender-reader" service) > "$W/service.txt" 2>&1 & P=$!
for _ in $(seq 60); do grep -q "is running" "$W/service.txt" && break; sleep 0.5; done
run "$H" "$W/source/mac/install.sh" > "$W/second.txt" 2>&1; code=$?
ok "updates and stops the service first" '[ $code = 0 ] && grep -q "is stopping" "$W/second.txt" && ! kill -0 $P 2>/dev/null'
ok "downloads no program twice" '[ ! -s "$W/log" ]'
ok "old code is gone, the index stays" '[ ! -e "$A/app/src/tender_reader/removed.py" ] && [ -e "$D/index/keep.db" ]'
echo n | run "$H" "$A/uninstall.sh" > "$W/third.txt" 2>&1; code=$?
ok "removes the app and keeps the index" '[ $code = 0 ] && [ ! -e "$A" ] && [ ! -e "$D/models" ] && [ ! -e "$H/Applications/Tender Reader.app" ] && [ -e "$D/index/keep.db" ] && [ -e "$D/settings.json" ]'
echo y | run "$H" "$W/source/mac/uninstall.sh" > "$W/fourth.txt" 2>&1
ok "removes everything when asked" '[ ! -e "$D" ]'
ok "tender files were never touched" '[ "$(cat "$H/Desktop/Tenders/HARBOR/a.txt")" = mine ]'
exit $bad
