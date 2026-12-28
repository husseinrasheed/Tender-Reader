# Shared by install.sh and uninstall.sh. Works with the bash 3.2 that comes with macOS.
ROOT="$HOME/.local/lib/TenderReader"
APP="$ROOT/app"
DATA="$HOME/.local/share/TenderReader"
EXE="$APP/.venv/bin/tender-reader"
BUNDLE="$HOME/Applications/Tender Reader.app"

stop_app() {
    [ -d "$APP" ] || return 0
    [ -x "$EXE" ] && { "$EXE" stop || true; }
    for _ in $(seq 30); do pgrep -f "$APP/.venv/bin/" >/dev/null || return 0; sleep 1; done
    pkill -f "$APP/.venv/bin/" || true
}
