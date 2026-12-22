#!/usr/bin/env bash
# Removes the Docker version of IFL Gamehost on Linux or macOS:  bash docker-uninstall.sh
# Offers a backup of your leagues, and deletes nothing until you type "delete".
set -u
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1

say() { printf '%s\n' "$*"; }
die() { printf '\n%s\n' "$*" >&2; exit 1; }
ask() { local a=''; read -r -p "$1" a || true; printf '%s' "$a"; }

# Gamehost's own files. Anything else in the folder is yours and stays.
FILES=(.dockerignore .env .env.new .gitattributes .gitignore "Docker Setup.bat" "Docker Uninstall.bat" Dockerfile
  "IFL Gamehost.bat" LICENSE README.md compose.yaml docker-helper.sh docker-setup.ps1 docker-setup.sh
  docker-uninstall.ps1 docker-uninstall.sh gamehost.pyw gamehost.sh gamehost_core.py gamehost_shim.js gamehost_web.py)
FOLDERS=(assets web __pycache__)

keep_reason() {      # why the Gamehost folder should stay, if it should
  if [ -e gamehost.json ] || [ -e servers ]; then echo "the desktop app keeps its leagues or settings there"
  elif [ -e .git ]; then
    if ! command -v git >/dev/null || ! changes="$(git status --porcelain 2>/dev/null)"; then echo "git can't check it for your own changes"
    elif [ -n "$changes$(git stash list)$(git log --oneline --branches --not --remotes)" ]; then echo "it has changes that aren't on GitHub"
    fi
  fi
}

# A function, so bash has read all of it before this file is deleted
main() {
  cd "$DIR" || exit 1
  [ -f compose.yaml ] && [ -f gamehost_web.py ] || die "Run this from the Gamehost folder (compose.yaml is missing)."
  command -v docker >/dev/null || die "Docker is not installed, so there is nothing to uninstall. You can delete this folder."
  DOCKER=(docker)
  if ! docker info >/dev/null 2>&1; then
    if command -v sudo >/dev/null && [ "$(id -u)" -ne 0 ]; then DOCKER=(sudo docker); fi
    "${DOCKER[@]}" info >/dev/null 2>&1 || die "Docker isn't running. Start it, then run this again."
  fi

  keep="$(keep_reason)"
  say "IFL Gamehost - uninstall the Docker version"
  say ""
  say "This permanently deletes:"
  say "  - the Gamehost containers, and every league, setting, video and log in them"
  say "  - the Docker images Gamehost uses, unless something else uses them"
  if [ -n "$keep" ]; then say "  - .env. The rest of $DIR stays, because $keep."
  else say "  - Gamehost's files in $DIR"; fi
  say "Docker itself stays installed."
  say ""

  backup=''
  case "$(ask 'Save a copy of your leagues first? [Y/n] ')" in [Nn]*) ;; *) backup="$(dirname "$DIR")/gamehost-backup-$(date +%Y%m%d-%H%M%S)" ;; esac
  [ "$(ask 'Type delete to uninstall: ')" = delete ] || die "Nothing was changed."

  if [ -n "$backup" ]; then
    say ""
    say "Stopping Gamehost and saving a copy. Each league is saved first..."
    "${DOCKER[@]}" compose stop || die "Docker could not stop Gamehost. Nothing was deleted."
    cid="$("${DOCKER[@]}" compose ps -aq gamehost)"
    if [ -z "$cid" ]; then
      "${DOCKER[@]}" compose up --no-start --no-deps --no-build gamehost
      cid="$("${DOCKER[@]}" compose ps -aq gamehost)"
    fi
    [ -n "$cid" ] && (umask 077; mkdir "$backup") && "${DOCKER[@]}" cp "$cid:/data" "$backup/" && [ -d "$backup/data" ] ||
      die "The copy could not be made, so nothing was deleted. Gamehost is stopped; start it with: docker compose up -d"
    [ "${DOCKER[0]}" != sudo ] || sudo chown -R "$(id -u):$(id -g)" "$backup"
    say "Saved in $backup"
  fi

  images=("$(sed -n 's/^FROM //p' Dockerfile | head -n 1)" "$(sed -n 's/^ *image: *\(docker:.*\)$/\1/p' compose.yaml | head -n 1)")
  say ""
  say "Removing Gamehost from Docker..."
  "${DOCKER[@]}" compose down --volumes || die "Docker could not remove everything. The messages above say why. No files were deleted."
  for image in ifl-gamehost "${images[@]}"; do      # without force, so images in use elsewhere stay
    [ -n "$image" ] && "${DOCKER[@]}" image inspect "$image" >/dev/null 2>&1 || continue
    "${DOCKER[@]}" image rm "$image" >/dev/null 2>&1 && say "Removed image $image" || say "Kept image $image: something else uses it"
  done

  if [ -n "$keep" ]; then
    rm -f .env .env.new
  else
    rm -f -- "${FILES[@]}"
    rm -rf -- "${FOLDERS[@]}" .git
    cd ..
    rmdir "$DIR" 2>/dev/null || say "Kept $DIR, because it has other files in it: $(ls -A "$DIR" | head -n 10 | tr '\n' ' ')"
  fi

  say ""
  say "Gamehost is uninstalled."
  [ -z "$backup" ] || say "Your leagues are in $backup"
  others="$("${DOCKER[@]}" volume ls -q | grep '_gamehost-data$')"
  [ -z "$others" ] || { say "Leagues from other copies of Gamehost are still in these Docker volumes:"; say "$others"; }
  exit 0
}
main
