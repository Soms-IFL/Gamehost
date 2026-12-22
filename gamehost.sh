#!/usr/bin/env bash
# IFL Gamehost launcher for Linux.
#
#   ./gamehost.sh                    open Gamehost (keeps this terminal)
#   ./gamehost.sh --detach           open Gamehost in the background and return
#   ./gamehost.sh --minimized        open minimized (also starts servers marked to start)
#   ./gamehost.sh --install-shortcut add IFL Gamehost to your applications menu
#   ./gamehost.sh --check            check requirements only
#
# Gamehost is a desktop app, so it needs a graphical session. On a headless VPS,
# run its web panel in Docker instead (see README.md).

set -u
cd "$(dirname "$(readlink -f "$0")")" || exit 1
HERE="$(pwd)"

say()  { printf '%s\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
fail() { printf '  \033[31m✗\033[0m %s\n' "$*"; }

ask_yes() {  # ask_yes "question"  -> 0 for yes (default no)
  [ -t 0 ] || return 1
  local a
  read -r -p "  $1 [y/N] " a
  [[ "$a" =~ ^[Yy] ]]
}

sudo_cmd() {
  if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo "$@"; fi
}

# Install a package with whatever package manager this system has.
# pkg_install <apt name> <dnf name> <pacman name> <zypper name>
pkg_install() {
  if command -v apt-get >/dev/null; then sudo_cmd apt-get update && sudo_cmd apt-get install -y "$1"
  elif command -v dnf >/dev/null; then sudo_cmd dnf install -y "$2"
  elif command -v yum >/dev/null; then sudo_cmd yum install -y "$2"
  elif command -v pacman >/dev/null; then sudo_cmd pacman -S --needed --noconfirm "$3"
  elif command -v zypper >/dev/null; then sudo_cmd zypper install -y "$4"
  else return 1
  fi
}

DETACH=0; CHECK_ONLY=0; SHORTCUT=0; ARGS=()
for a in "$@"; do
  case "$a" in
    --detach) DETACH=1 ;;
    --check) CHECK_ONLY=1 ;;
    --install-shortcut) SHORTCUT=1 ;;
    -h|--help) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) ARGS+=("$a") ;;
  esac
done

say "IFL Gamehost"
problems=0

# --- Python 3
PY="$(command -v python3 || true)"
if [ -z "$PY" ] && command -v python >/dev/null && python -c 'import sys; sys.exit(sys.version_info[0] != 3)' 2>/dev/null; then
  PY="$(command -v python)"
fi
if [ -z "$PY" ]; then
  fail "Python 3 is not installed."
  if ask_yes "Install it now (needs sudo)?" && pkg_install python3 python3 python python3; then
    PY="$(command -v python3 || true)"
  fi
  [ -n "$PY" ] || { say "  Install Python 3 with your package manager, then run this again."; exit 1; }
fi
ok "Python $("$PY" -c 'import platform; print(platform.python_version())')"

# --- Tkinter (the GUI toolkit; many distros ship it separately)
if ! "$PY" -c 'import tkinter' 2>/dev/null; then
  fail "Tkinter is missing (the package is python3-tk, python3-tkinter or tk)."
  if ask_yes "Install it now (needs sudo)?"; then
    pkg_install python3-tk python3-tkinter tk python3-tk || true
  fi
  if ! "$PY" -c 'import tkinter' 2>/dev/null; then
    say "  Install Tkinter for Python 3 with your package manager, then run this again."
    exit 1
  fi
fi
TKV="$("$PY" -c 'import tkinter; print(tkinter.TkVersion)')"
ok "Tk $TKV"
if "$PY" -c 'import tkinter,sys; sys.exit(tkinter.TkVersion >= 8.7)'; then
  warn "Tk $TKV can't draw SVG, so the IFL crest and rounded corners are left out. Tk 9 shows them."
fi

# --- Node.js 18+ (Gamecast itself)
if command -v node >/dev/null; then
  NV="$(node --version 2>/dev/null)"
  NMAJ="${NV#v}"; NMAJ="${NMAJ%%.*}"
  if [ "${NMAJ:-0}" -ge 18 ] 2>/dev/null; then ok "Node.js $NV"
  else warn "Node.js $NV is too old; Gamecast needs 18 or newer (https://nodejs.org/)."; problems=1
  fi
else
  warn "Node.js is not installed. Gamecast needs Node.js 18 or newer."
  warn "Install it from https://nodejs.org/ or your package manager (Gamecast's setup.sh can install it too)."
  problems=1
fi

# --- git (optional: used to download and update Gamecast; otherwise a zip is used)
if command -v git >/dev/null; then ok "git $(git --version | awk '{print $3}')"
else warn "git is not installed; Gamehost will download Gamecast as a zip instead."
fi

# --- Fonts: the Gamecast site's Inter and Barlow Condensed, installed for this user only
FONT_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/fonts/ifl-gamehost"
if [ -d "$HERE/assets/fonts" ]; then
  need_fonts=0
  for f in "$HERE"/assets/fonts/*.ttf; do
    [ -f "$FONT_DIR/$(basename "$f")" ] || need_fonts=1
  done
  if [ "$need_fonts" -eq 1 ]; then
    if mkdir -p "$FONT_DIR" && cp "$HERE"/assets/fonts/*.ttf "$FONT_DIR"/; then
      command -v fc-cache >/dev/null && fc-cache -f "$FONT_DIR" >/dev/null 2>&1
      ok "Installed the Gamecast fonts to $FONT_DIR"
    else
      warn "Could not install the fonts to $FONT_DIR; Gamehost will use the system font."
    fi
  else
    ok "Gamecast fonts installed"
  fi
fi

# --- Menu shortcut
if [ "$SHORTCUT" -eq 1 ]; then
  APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  mkdir -p "$APPS"
  cat > "$APPS/ifl-gamehost.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=IFL Gamehost
Comment=Host IFL Gamecast servers
Exec="$HERE/gamehost.sh" --detach
Path=$HERE
Icon=$HERE/assets/IFL.svg
Terminal=false
Categories=Network;Game;
EOF
  chmod +x "$APPS/ifl-gamehost.desktop" "$HERE/gamehost.sh" 2>/dev/null
  command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" >/dev/null 2>&1
  ok "Added IFL Gamehost to your applications menu"
fi

[ "$CHECK_ONLY" -eq 1 ] && exit "$problems"

# --- Desktop session
if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
  fail "No desktop session found (DISPLAY is not set)."
  say "  Gamehost is a window app. Run it on a desktop or over 'ssh -X', or use the web panel on a headless server (see Running in Docker in README.md)."
  exit 1
fi

if [ "$DETACH" -eq 1 ]; then
  nohup "$PY" "$HERE/gamehost.pyw" ${ARGS[@]+"${ARGS[@]}"} >/dev/null 2>&1 &
  ok "Gamehost opened in the background (PID $!)"
else
  say "  Opening Gamehost. Closing this terminal closes Gamehost; use --detach to avoid that."
  exec "$PY" "$HERE/gamehost.pyw" ${ARGS[@]+"${ARGS[@]}"}
fi
