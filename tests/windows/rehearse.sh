#!/bin/bash
# Rehearse install.ps1 and uninstall.ps1 on Linux. Usage: rehearse.sh PWSH EMPTY_FOLDER [MODELS_FOLDER]
# MODELS_FOLDER saves the 1.3 GB download when it already holds the models.
set -u
PWSH=$(realpath "$1"); W=$(realpath "$2"); MODELS=${3:-}; REPO=$(realpath "$(dirname "$0")/../..")
export DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1 UV_CACHE_DIR=${UV_CACHE_DIR:-$HOME/.cache/uv} UV_LINK_MODE=hardlink
bad=0; ok() { if eval "$2"; then echo "ok    $1"; else echo "FAIL  $1"; bad=1; fi; }

# A PATH without Tesseract, and a uv that lays out its folders as on Windows.
mkdir -p "$W/bin" "$W/source"; for t in ln sh bash curl chmod tr env uname ldd ldconfig sed grep cat id getconf; do ln -sf "$(command -v $t)" "$W/bin/$t" 2>/dev/null; done
cat > "$W/uv" <<X
#!/bin/bash
"$(command -v uv)" "\$@" || exit 1
while [ \$# -gt 0 ]; do [ "\$1" = --directory ] && D=\$2; shift; done
[ -n "\${D:-}" ] && { cd "\$D/.venv"; ln -sfn bin Scripts; for n in python tender-reader tender-reader-window; do [ -e bin/\$n ] && ln -sf \$n bin/\$n.exe; done; }; exit 0
X
chmod +x "$W/uv"
(cd "$REPO" && cp -r install.ps1 uninstall.ps1 pyproject.toml uv.lock README.md LICENSE src scripts connector "$W/source/"); rm -rf "$W/source/connector/.venv"
sed -i "s#\[Environment\]::GetFolderPath('Programs')#\$env:PUBLIC#" "$W"/source/*install.ps1
sed -i 's#^    Add-ToPath \$bin#    Note "PATH $bin"#' "$W/source/install.ps1"  # needs the registry
run() { local home=$1; shift; PATH="$W/bin:$W/tools" HOME="$HOME" "$PWSH" -NoProfile -File "$REPO/tests/windows/fake_windows.ps1" "$home" "$@"; }
mkdir -p "$W/tools"; H="$W/My User"; mkdir -p "$H/Desktop/Tenders/HARBOR"; echo mine > "$H/Desktop/Tenders/HARBOR/a.txt"
L="$H/AppData/Local"; D="$L/TenderReader"; A="$L/Programs/TenderReader"

echo "== a changed download"; ln -sf "$W/uv" "$W/tools/uv"
FAKE_BAD_DOWNLOAD=1 run "$W/Bad" "$W/source/install.ps1" n > "$W/bad.txt" 2>&1; code=$?
ok "stops with a clear reason" '[ $code = 1 ] && grep -q "not the expected file" "$W/bad.txt"'
ok "runs nothing from it" '! grep -q "^RUN" "$W/Bad/log.txt"'
rm "$W/tools/uv"
echo "== uv from its release"; run "$W/Uv" "$W/source/install.ps1" n > "$W/uv.txt" 2>&1
ok "checksum fits and uv.exe is unpacked" '[ -s "$W/Uv/.local/bin/uv.exe" ] && ! grep -q "expected file" "$W/uv.txt" && grep -q "PATH .*/.local/bin" "$W/Uv/log.txt"'
ln -sf "$W/uv" "$W/tools/uv"

echo "== first installation, 8 GB laptop, with Ollama"
[ -n "$MODELS" ] && mkdir -p "$D" && cp -al "$MODELS" "$D/models"
# The unpacked Tesseract is a Windows program, so the fake one hands over to this computer's.
export REAL_TESSERACT=$(command -v tesseract)
FAKE_MEMORY_GB=8 run "$H" "$W/source/install.ps1" y > "$W/first.txt" 2>&1; code=$?
ok "succeeds, with the self-check" '[ $code = 0 ] && [ $(grep -c "^OK " "$W/first.txt") = 4 ]'
ok "Tesseract: silent, this user only, no admin question" 'grep -q "RUN tesseract-setup.exe /S /CurrentUser /D=.*/TenderReader/tesseract \[RunAsInvoker\]" "$H/log.txt"'
ok "small model on 8 GB" 'grep -q "OLLAMA pull qwen3.5:2b" "$H/log.txt" && grep -q "qwen3.5:2b" "$D/settings.json"'
ok "shortcut" 'grep -q "tender-reader-window.exe\"" "$H/Public/Tender Reader.lnk"'
ok "start with Windows is set once" 'grep -q "\"login\": *true" "$A/installed.json"'
ok "guide is there" '[ -s "$A/app/src/tender_reader/guide.pdf" ]'
ok "licence is there" '[ -s "$A/app/LICENSE" ]'
ok "extension for Claude Desktop" '[ -s "$A/app/dist/tender-reader.mcpb" ]'
ok "no temporary files left" '! ls -d /tmp/TenderReader-* >/dev/null 2>&1'

echo "== update while the service runs"; mkdir -p "$D/index"; echo x > "$D/index/keep.db"; : > "$H/log.txt"; echo old > "$A/app/src/tender_reader/removed.py"
(export TENDER_READER_DATA="$D"; "$A/app/.venv/bin/tender-reader" folder "$H/Desktop/Tenders" >/dev/null; exec "$A/app/.venv/bin/tender-reader" service) > "$W/service.txt" 2>&1 & P=$!
for i in $(seq 60); do grep -q "is running" "$W/service.txt" && break; sleep 0.5; done
run "$H" "$W/source/install.ps1" n > "$W/second.txt" 2>&1; code=$?
ok "succeeds" '[ $code = 0 ]'
ok "stopped the service first" 'grep -q "is stopping" "$W/second.txt" && ! kill -0 $P 2>/dev/null'
ok "downloads and installs nothing twice" '! grep -q "DOWNLOAD\|RUN" "$H/log.txt"'
ok "old code is gone, index and settings stay" '[ ! -e "$A/app/src/tender_reader/removed.py" ] && [ -e "$D/index/keep.db" ] && grep -q "2b" "$D/settings.json"'
ok "still remembers what it installed" 'grep -q "\"tesseract\": *true" "$A/installed.json"'

echo "== uninstall, keep the index"; : > "$H/log.txt"
run "$H" "$A/uninstall.ps1" n > "$W/third.txt" 2>&1; code=$?
ok "succeeds" '[ $code = 0 ]'
ok "program, models and Tesseract are gone" '[ ! -e "$A" ] && [ ! -e "$D/models" ] && [ ! -e "$D/tesseract" ] && [ ! -e "$H/Public/Tender Reader.lnk" ]'
ok "index and settings are kept" '[ -e "$D/index/keep.db" ] && [ -e "$D/settings.json" ]'
echo "== uninstall, delete everything"
run "$H" "$W/source/uninstall.ps1" x -More DeleteIndex > "$W/fourth.txt" 2>&1; code=$?
ok "nothing is left" '[ $code = 0 ] && [ ! -e "$D" ]'
ok "tender files were never touched" '[ "$(cat "$H/Desktop/Tenders/HARBOR/a.txt")" = mine ]'
exit $bad
