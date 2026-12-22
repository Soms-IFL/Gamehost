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
port_used() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

say "IFL Gamehost - Docker setup"
[ -f compose.yaml ] && [ -f Dockerfile ] || die "Run this from the Gamehost folder (compose.yaml is missing)."

# --- Docker
if ! command -v docker >/dev/null; then
  [ "$(uname)" = Linux ] || die "Install Docker Desktop from https://www.docker.com/products/docker-desktop/ and run this again."
  say "Docker is not installed. It can be installed with Docker's own script from https://get.docker.com (needs sudo)."
  case "$(ask 'Install it now? [y/N] ')" in [Yy]*) ;; *) die "Install Docker, then run this again." ;; esac
  command -v curl >/dev/null || die "curl is needed for that. Install curl, then run this again."
  tmp="$(mktemp)"
  curl -fsSL https://get.docker.com -o "$tmp" && sh "$tmp" || die "Docker could not be installed. See https://docs.docker.com/engine/install/"
  rm -f "$tmp"
fi
DOCKER=(docker)
if ! docker info >/dev/null 2>&1; then
  if command -v sudo >/dev/null && [ "$(id -u)" -ne 0 ]; then
    say "Your user can't use Docker directly, so this uses sudo."
    DOCKER=(sudo docker)
  fi
  if ! "${DOCKER[@]}" info >/dev/null 2>&1; then
    die "Docker isn't running. Start it (Docker Desktop, or: sudo systemctl start docker), then run this again."
  fi
fi
"${DOCKER[@]}" compose version >/dev/null 2>&1 || die "Docker Compose is missing. Install the docker-compose-plugin package, then run this again."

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
"${DOCKER[@]}" compose up -d --build || die "Docker could not start Gamehost. The messages above say why."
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
