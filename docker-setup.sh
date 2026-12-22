#!/usr/bin/env bash
# Sets up IFL Gamehost's web panel in Docker on Linux or macOS:  bash docker-setup.sh
# Safe to run again: it keeps your answers in .env and your leagues in Docker's gamehost-data volume.
set -u
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1

say() { printf '%s\n' "$*"; }
die() { printf '\n%s\n' "$*" >&2; exit 1; }
ask() { local a=''; read -r -p "$1" a || true; printf '%s' "$a"; }

# .env values are written in single quotes, which Compose reads literally
get_env() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -n 1 | sed "s/^'\(.*\)'\$/\1/"; }
set_env() {
  local rest=''
  [ -f .env ] && rest="$(grep -v "^$1=" .env)"
  (umask 077; { [ -z "$rest" ] || printf '%s\n' "$rest"; printf "%s='%s'\n" "$1" "$2"; } > .env.new) &&
    mv .env.new .env || die "Could not write .env."
}
as_root() { if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo "$@"; fi; }
# Install the first of these packages that this system has
install_pkg() {
  local p
  if command -v apt-get >/dev/null; then as_root apt-get update -qq; fi
  for p in "$@"; do
    if command -v apt-get >/dev/null; then as_root apt-get install -y "$p" && return
    elif command -v dnf >/dev/null; then as_root dnf install -y "$p" && return
    elif command -v yum >/dev/null; then as_root yum install -y "$p" && return
    elif is_arch; then arch_install "$p" && return
    elif command -v zypper >/dev/null; then as_root zypper --non-interactive install "$p" && return
    elif command -v apk >/dev/null; then as_root apk add "$p" && return
    fi
  done
  return 1
}
# Arch, CachyOS, Manjaro and the like. (On Debian, "pacman" is a game.)
is_arch() { command -v pacman >/dev/null && ! command -v apt-get >/dev/null && ! command -v dnf >/dev/null; }
# These need a full upgrade: old package lists point to files the mirrors have deleted, and
# upgrading only some packages can break the system. pacman lists the changes and asks first.
arch_install() { as_root pacman -Syu --needed "$@"; }
port_used() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

say "IFL Gamehost - Docker setup"
[ -f compose.yaml ] && [ -f Dockerfile ] || die "Run this from the Gamehost folder (compose.yaml is missing)."

# --- Docker
if ! command -v docker >/dev/null; then
  [ "$(uname)" = Linux ] || die "Install Docker Desktop from https://www.docker.com/products/docker-desktop/ and run this again."
  if is_arch; then
    say "Docker is not installed. It can be installed with pacman, which also updates the rest of your system (needs sudo)."
    case "$(ask 'Install it now? [y/N] ')" in [Yy]*) ;; *) die "Install Docker, then run this again." ;; esac
    arch_install docker docker-compose docker-buildx ||
      die "Docker could not be installed. Try: sudo pacman -Syu docker docker-compose docker-buildx"
  else
    say "Docker is not installed. It can be installed with Docker's own script from https://get.docker.com (needs sudo)."
    case "$(ask 'Install it now? [y/N] ')" in [Yy]*) ;; *) die "Install Docker, then run this again." ;; esac
    command -v curl >/dev/null || install_pkg curl || die "curl is needed for that. Install curl, then run this again."
    tmp="$(mktemp)"
    curl -fsSL https://get.docker.com -o "$tmp" && sh "$tmp" || die "Docker could not be installed. See https://docs.docker.com/engine/install/"
    rm -f "$tmp"
  fi
fi
DOCKER=(docker)
if ! docker info >/dev/null 2>&1; then
  if command -v sudo >/dev/null && [ "$(id -u)" -ne 0 ]; then
    say "Your user can't use Docker directly, so this uses sudo."
    DOCKER=(sudo docker)
  fi
  if ! "${DOCKER[@]}" info >/dev/null 2>&1 && command -v systemctl >/dev/null; then
    say "Docker isn't running. Starting it..."
    as_root systemctl enable --now docker
  fi
  if ! "${DOCKER[@]}" info >/dev/null 2>&1; then
    # A kernel upgrade removes the running kernel's modules, which Docker needs
    if is_arch && [ ! -d "/usr/lib/modules/$(uname -r)" ]; then
      die "Docker can't start until you restart the computer, because the kernel was updated. Restart, then run this again."
    fi
    die "Docker isn't running. Start it (Docker Desktop, or: sudo systemctl start docker), then run this again."
  fi
fi
# Some distributions package Docker without these two
has_plugin() { "${DOCKER[@]}" "$1" version >/dev/null 2>&1; }
missing=''
has_plugin compose || missing="Compose"
has_plugin buildx || missing="${missing:+$missing and }Buildx"
if [ -n "$missing" ]; then
  [ "$(uname)" = Linux ] || die "Gamehost also needs Docker $missing. Update Docker Desktop, then run this again."
  say "Gamehost also needs Docker $missing, not installed here."
  if is_arch; then say "Installing with pacman also updates the rest of your system."; fi
  case "$(ask 'Install it now? [y/N] ')" in [Yy]*) ;; *) die "Install Docker $missing, then run this again." ;; esac
  if is_arch; then
    arch_install docker-compose docker-buildx
  else
    has_plugin compose || install_pkg docker-compose-plugin docker-compose-v2 docker-cli-compose docker-compose
    has_plugin buildx || install_pkg docker-buildx-plugin docker-buildx docker-cli-buildx
  fi
  has_plugin compose && has_plugin buildx ||
    die "Docker $missing could not be installed. See https://docs.docker.com/engine/install/ and run this again."
fi

# --- Settings
running="$("${DOCKER[@]}" compose ps -q gamehost 2>/dev/null)"
say ""
if [ -n "$(get_env GAMEHOST_PASSWORD)" ]; then pw_hint="Enter keeps the current one"; else pw_hint="Enter to have one made for you"; fi
while :; do
  read -r -s -p "Panel password ($pw_hint): " pw || true
  say ""
  case "$pw" in *"'"*|*\\*) say "Leave out ' and \\ please." ;; *) break ;; esac
done
[ -z "$pw" ] || set_env GAMEHOST_PASSWORD "$pw"

tz="$(get_env TZ)"
[ -n "$tz" ] || tz="${TZ:-}"
[ -n "$tz" ] || tz="$(timedatectl show -p Timezone --value 2>/dev/null)"
[ -n "$tz" ] || tz="$(readlink /etc/localtime 2>/dev/null | sed -n 's|.*zoneinfo/||p')"
[ -n "$tz" ] || tz=UTC
while :; do
  a="$(ask "Time zone for game times [$tz]: ")"
  case "$a" in *[!A-Za-z0-9_+/-]*) say "Use a name like America/New_York." ;; *) break ;; esac
done
set_env TZ "${a:-$tz}"

leagues="$(get_env LEAGUE_PORTS)"; leagues="${leagues:-3000-3009}"      # chosen in the panel
league_from="${leagues%-*}"; league_to="${leagues#*-}"
port="$(get_env PANEL_PORT)"; port="${port:-8080}"
busy_port() {     # the first port in use from $1 to $2, if any
  local p
  for ((p = $1; p <= $2; p++)); do port_used "$p" && { printf '%s' "$p"; return; }; done
}
if [ -z "$running" ]; then
  busy="$(busy_port "$league_from" "$league_to")"
  if [ -n "$busy" ]; then       # move the leagues to the next free thousand: 4000-4009, 5000-5009...
    size=$((league_to - league_from)); found=''
    for from in 4000 5000 6000 7000 9000 10000 11000 12000; do
      to=$((from + size))
      { [ "$from" -le 8080 ] && [ "$to" -ge 8080 ]; } && continue       # the panel's, inside the container
      { [ "$from" -le "$port" ] && [ "$to" -ge "$port" ]; } && continue
      [ -z "$(busy_port "$from" "$to")" ] && { found=1; break; }
    done
    [ -n "$found" ] || die "Port $busy is in use, and no other free ports were found for the leagues. Set LEAGUE_PORTS in .env, then run this again."
    say "Port $busy is in use, so the leagues will use $from-$to instead of $leagues."
    league_from=$from; league_to=$to; leagues="$from-$to"
    set_env LEAGUE_PORTS "$leagues"
  fi
fi
if [ -z "$running" ]; then
  while port_used "$port"; do port=$((port + 1)); done
fi
while :; do
  a="$(ask "Port for the panel [$port]: ")"; a="${a:-$port}"
  if [[ "$a" =~ ^[1-9][0-9]{0,4}$ ]] && [ "$a" -le 65535 ] && { [ "$a" -lt "$league_from" ] || [ "$a" -gt "$league_to" ]; }; then break; fi
  say "Use a number from 1 to 65535 that isn't $leagues (the leagues use those)."
done
port="$a"
set_env PANEL_PORT "$port"

# --- Build and start
say ""
say "Building and starting Gamehost. The first time takes a few minutes..."
# Docker itself downloads the images, and its built-in builder (named after the context) builds. A
# separate builder container, if one is selected, has its own DNS, which doesn't work on every computer.
for image in "$(sed -n 's/^FROM //p' Dockerfile | head -n 1)" "$(sed -n 's/^ *image: *\(docker:.*\)$/\1/p' compose.yaml | head -n 1)"; do
  [ -n "$image" ] || continue
  for try in 1 2 3; do
    "${DOCKER[@]}" pull "$image" && break
    if [ "$try" = 3 ]; then
      "${DOCKER[@]}" image inspect "$image" >/dev/null 2>&1 || die "Docker could not download $image. Check this computer's internet connection and DNS, then run this again."
    else say "Trying again..."; sleep 3; fi
  done
done
builder="$("${DOCKER[@]}" context show 2>/dev/null)"; builder="${builder:-default}"
with_builder() { if [ "${DOCKER[0]}" = sudo ]; then sudo env BUILDX_BUILDER="$builder" "$@"; else BUILDX_BUILDER="$builder" "$@"; fi; }
if ! with_builder docker compose build gamehost; then
  say ""
  say "That didn't work. Trying again with this computer's own network..."
  with_builder docker build --network host -t ifl-gamehost . || die "Docker could not build Gamehost. The messages above say why."
fi
"${DOCKER[@]}" compose up -d --no-build || die "Docker could not start Gamehost. The messages above say why."
for _ in $(seq 60); do
  ready="$("${DOCKER[@]}" compose exec -T gamehost python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3); print('ready')" 2>/dev/null)"
  [ "$ready" = ready ] && break
  sleep 1
done
if [ "${ready:-}" != ready ]; then
  "${DOCKER[@]}" compose logs --tail 30 gamehost
  die "Gamehost started but isn't answering. Its log is above."
fi

ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
say ""
say "Gamehost is running."
say "  On this computer:  http://localhost:$port"
[ -z "$ip" ] || say "  On your network:   http://$ip:$port"
if [ -n "$(get_env GAMEHOST_PASSWORD)" ]; then say "  Password:          the one you chose"
else say "  Password:          $("${DOCKER[@]}" compose exec -T gamehost cat /data/web-password.txt)"; fi
say "  Leagues:           ports $leagues"
say ""
say "Sign in and choose Add server. Before opening the panel to the internet, read \"On the internet\" in README.md."
