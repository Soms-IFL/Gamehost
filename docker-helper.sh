#!/bin/sh
# Applies the container settings chosen in the web panel. Runs in the "helper" container of
# compose.yaml, which can control Docker; the panel can't, and only leaves a request here:
#   /control/request/request   ID=<id>, then NAME=value lines (written by the panel, read-only here)
#   /control/status/result     "<id> applying|done|failed", then a message (read-only for the panel)
#   /control/status/alive      touched while this is waiting for requests
# The request is not trusted: only the names and values that valid() accepts reach .env.
set -u
PROJECT="${HELPER_PROJECT:-/project}"
CONTROL="${HELPER_CONTROL:-/control}"
WAIT="${HELPER_WAIT:-90}"               # seconds the panel gets to answer with its new settings
ENV_FILE="$PROJECT/.env"
NAMES="PANEL_PORT PANEL_BIND LEAGUE_PORTS LEAGUE_BIND TZ STOP_GRACE MEMORY_LIMIT CPU_LIMIT RESTART_POLICY GAMEHOST_PASSWORD"

valid() {
  case "$1" in
    PANEL_PORT) p='[1-9][0-9]{0,4}' ;;
    LEAGUE_PORTS) p='[1-9][0-9]{3,4}-[1-9][0-9]{3,4}' ;;
    PANEL_BIND|LEAGUE_BIND) p='([0-9.]{7,15}:)?' ;;
    TZ) p='[A-Za-z0-9_+/-]{1,64}' ;;
    STOP_GRACE) p='[1-9][0-9]{0,2}s' ;;
    MEMORY_LIMIT) p='0|[1-9][0-9]{2,6}m' ;;
    CPU_LIMIT) p='[0-9]{1,3}([.][0-9]{1,2})?' ;;
    RESTART_POLICY) p='unless-stopped|no' ;;
    GAMEHOST_PASSWORD) p="[^'\\\\[:cntrl:]]{1,200}" ;;   # .env values are in single quotes
    *) return 1 ;;
  esac
  printf '%s\n' "$2" | grep -Eqx -- "$p"
}

result() {      # result <id> <state> <message>
  printf '%s %s\n%s\n' "$1" "$2" "$3" > "$CONTROL/status/result.new" &&
    mv "$CONTROL/status/result.new" "$CONTROL/status/result"
}

# This container's labels say which Compose project it belongs to, and where that is on the host.
label() { docker inspect -f "{{index .Config.Labels \"com.docker.compose.$1\"}}" "$(hostname)"; }

find_project() {
  name="$(label project)" && [ -n "$name" ] || return 1
  dir="$(label project.working_dir)"
  # Docker Desktop's name for a Windows folder
  case "$dir" in
    [A-Za-z]:*) dir="/run/desktop/mnt/host/$(printf '%s' "$dir" | cut -c1 | tr '[:upper:]' '[:lower:]')$(printf '%s' "$dir" | cut -c3- | tr '\\' '/')" ;;
  esac
  # Folders in compose.yaml are relative to that one; let Compose find it here too
  [ -e "$dir" ] || { mkdir -p "$(dirname "$dir")" && ln -s "$PROJECT" "$dir"; } || return 1
  # The same compose files the project was started with, so your own additions are kept
  files=''
  old_ifs="$IFS"; IFS=,
  for f in $(label project.config_files); do
    f="${f##*[/\\]}"
    [ -f "$PROJECT/$f" ] && files="$files:$PROJECT/$f"
  done
  IFS="$old_ifs"
  if [ "${files:-:$PROJECT/compose.yaml}" = ":$PROJECT/compose.yaml" ]; then
    files=":$PROJECT/compose.yaml"
    for f in compose.override.yml compose.override.yaml; do
      if [ -f "$PROJECT/$f" ]; then files=":$PROJECT/compose.yaml:$PROJECT/$f"; fi
    done
  fi
}

compose() {
  COMPOSE_FILE="${files#:}" COMPOSE_PATH_SEPARATOR=: \
    docker compose --ansi never -p "$name" --project-directory "$dir" --env-file "$ENV_FILE" "$@"
}

start() {       # recreate Gamehost with what is in .env, and wait until it answers
  out="$(compose up -d --no-deps --no-build --pull never gamehost 2>&1)" || return 1
  out="Gamehost didn't answer with these settings."
  n=0
  while [ "$n" -lt "$WAIT" ]; do
    cid="$(compose ps -q gamehost 2>/dev/null)"
    [ -n "$cid" ] && docker exec "$cid" python3 -c \
      "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=5)" \
      >/dev/null 2>&1 && return 0
    n=$((n + 1)); sleep 1
  done
  return 1
}

write_env() { printf '%s\n' "$1" | sed '/./,$!d' > "$ENV_FILE"; }      # in place, so its owner and mode stay

apply() {       # apply <id> <request>
  if ! find_project; then
    result "$1" failed "The helper can't reach Docker. Nothing was changed."; return
  fi
  if [ ! -f "$ENV_FILE" ]; then
    (umask 077; : > "$ENV_FILE")
    chown "$(stat -c %u:%g "$PROJECT/compose.yaml")" "$ENV_FILE" 2>/dev/null
  fi
  old="$(cat "$ENV_FILE")" new="$old"
  for key in $NAMES; do
    printf '%s\n' "$2" | grep -q "^$key=" || continue
    value="$(printf '%s\n' "$2" | sed -n "s/^$key=//p" | tail -n 1)"
    if ! valid "$key" "$value"; then
      result "$1" failed "$key has a value that isn't allowed. Nothing was changed."; return
    fi
    new="$(printf '%s\n' "$new" | grep -v "^$key=")
$key='$value'"
  done
  if ! write_env "$new"; then
    write_env "$old"
    result "$1" failed "Could not write .env. Nothing was changed."; return
  fi
  result "$1" applying ''
  echo "Applying container settings..."
  if start; then
    echo "Done."
    result "$1" done ''
    return
  fi
  why="$(printf '%s\n' "$out" | grep -v '^[[:space:]]*$' | tail -n 2)"
  echo "Failed; going back to the previous settings. $why"
  write_env "$old"
  if start; then
    result "$1" failed "Gamehost went back to the previous settings. Docker said: $why"
  else
    echo "Could not start Gamehost again: $out"
    result "$1" failed "Docker said: $why"
  fi
}

version="$(cksum < "$0")"
while :; do
  touch "$CONTROL/status/alive"
  if [ -f "$CONTROL/request/request" ]; then
    request="$(head -c 4000 "$CONTROL/request/request" 2>/dev/null)"
    id="$(printf '%s\n' "$request" | sed -n 's/^ID=//p' | head -n 1)"
    last="$(head -n 1 "$CONTROL/status/result" 2>/dev/null)"
    if printf '%s\n' "$id" | grep -Eqx '[0-9a-f]{16}'; then
      case "$last" in "$id done"|"$id failed") ;; *) apply "$id" "$request" ;; esac
    fi
  fi
  [ "$(cksum < "$0")" = "$version" ] || exec sh "$0"      # Gamehost was updated
  [ -z "${HELPER_ONCE:-}" ] || exit 0
  sleep 2
done
