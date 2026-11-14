#!/usr/bin/env bash
#
# @NAME@ launcher for Linux (a Steam Deck's SteamOS, or any x86-64 desktop
# with Vulkan): runs the native build, Direct3D 11 over Vulkan through
# DXVK-native, with no Proton or Wine.
#
# The bundle runs where it was unpacked. lib/ beside the executable holds
# DXVK, vkd3d-shader and the libraries a Deck's host lacks (the exe's
# RUNPATH is $ORIGIN/lib); the host gives glibc, Vulkan and the window
# system. Everything the game keeps lives under <root>: game_files/ (the
# dump), hdd/ (saves), config/, logs/. Installed by install.sh (this
# script in <root>/versions/<v>/), <root> is the install's; unpacked, it is
# this folder unless @ROOT_ENV@ names another, which keeps saves out of a
# folder a newer bundle replaces. Settings: launch.env.default beside this script, then
# <root>/config/launch.env (KEY=value lines, yours win). Options: the game
# reads config.default.toml beside its executable, then
# <root>/config/config.toml, which holds only the keys you change.
#
# One launch at a time: <root>/state/launch.lock is held while the game
# runs. It is not the bench's run lock; a bench on the same machine checks
# for a running game itself (scripts/running_game.py).
#
set -euo pipefail

HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# install.sh's layout: <root>/current -> versions/<v>, state/layout. The
# install owns its root, so @ROOT_ENV@ (an unpacked bundle's) never moves it.
if [ "$(basename "$(dirname "$HERE")")" = versions ] && [ -f "$HERE/../../state/layout" ]; then
    ROOT="$(cd -P "$HERE/../.." && pwd)"
else
    ROOT="${@ROOT_ENV@:-$HERE}"
fi
ROOT="$(mkdir -p "$ROOT" && cd -P "$ROOT" && pwd)"

fail() {
    echo "@NAME@: $*" >&2
    if { [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; } && command -v notify-send >/dev/null; then
        notify-send -a "@NAME@" "@NAME@ cannot start" "$*" || true
    fi
    exit 1
}

# A message for the player, not an error: a notification, else a window
# that closes by itself.
tell() {
    echo "@NAME@: $*" >&2
    { [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; } || return 0
    if command -v notify-send >/dev/null && notify-send -a "@NAME@" -t 10000 "@NAME@" "$*" 2>/dev/null; then
        return 0
    fi
    if command -v zenity >/dev/null; then
        zenity --info --title "@NAME@" --text "$*" --timeout 10 >/dev/null 2>&1 || true
    elif command -v kdialog >/dev/null; then
        kdialog --title "@NAME@" --passivepopup "$*" 10 >/dev/null 2>&1 || true
    fi
}

# KEY=value lines; blank lines and # comments skipped; anything else is an
# error with its line number, so a typo is not silently ignored.
load_env() {
    local file=$1 n=0 line
    [ -f "$file" ] || return 0
    while IFS= read -r line || [ -n "$line" ]; do
        n=$((n + 1))
        line="${line%$'\r'}"
        case "$line" in ''|'#'*) continue ;; esac
        [[ "$line" =~ ^[A-Za-z_][A-Za-z0-9_]*= ]] || fail "$file:$n: not a KEY=value line: $line"
        export "${line%%=*}=${line#*=}"
    done < "$file"
}

# Steam's Game Mode, or a nested gamescope on a desktop. The game then
# hands gamescope the frame to scale (present.surface=auto -> internal),
# so Steam's scaling filter (FSR) applies. A line in config/launch.env wins.
if [ -z "${RECOMP_HOST_GAMESCOPE:-}" ] \
    && { [ "${XDG_CURRENT_DESKTOP:-}" = gamescope ] || [ -n "${GAMESCOPE_WAYLAND_DISPLAY:-}" ]; }; then
    export RECOMP_HOST_GAMESCOPE=1
fi

load_env "$HERE/launch.env.default"
load_env "$ROOT/config/launch.env"
# DXVK-native picks its window system by this name; the game's windows are
# SDL3's.
export DXVK_WSI_DRIVER="${DXVK_WSI_DRIVER:-SDL3}"

# Before anything touches logs/: the running game's logs are trimmed by the
# next launch, which must not be a second one. The game is exec'd with fd 9
# open, so the lock stays held until it exits.
mkdir -p "$ROOT/state"
if command -v flock >/dev/null; then
    exec 9>>"$ROOT/state/launch.lock"
    if ! flock -n 9; then
        tell "@NAME@ is already starting or running."
        exit 0
    fi
fi

GAME_FILES="$ROOT/game_files"
[ -f "$GAME_FILES/default.xbe" ] || GAME_FILES="$HERE/game_files"
[ -f "$GAME_FILES/default.xbe" ] || fail "no game files at $ROOT/game_files/default.xbe"

mkdir -p "$ROOT/config" "$ROOT/logs"

stamp=$(date +%Y%m%d-%H%M%S)
log="$ROOT/logs/game-$stamp.log"
# The newest LOG_KEEP logs, this one included.
keep=${LOG_KEEP:-10}
ls -1t "$ROOT"/logs/game-*.log 2>/dev/null | tail -n +"$keep" | while IFS= read -r old; do rm -f -- "$old"; done || true
# And no log of an earlier launch over LOG_MAX_MB (64): a trace left on in
# launch.env can write gigabytes. Its first and last halves are kept.
cap_log() {   # $1: file, $2: bytes kept at each end
    local f=$1 n=$2 size
    size=$(wc -c < "$f" | tr -d ' ')
    [ "$size" -gt $((2 * n)) ] || return 0
    {
        head -c "$n" "$f"
        printf '\n[launcher: %s bytes cut here (LOG_MAX_MB)]\n' $((size - 2 * n))
        tail -c "$n" "$f"
    } > "$f.cap" && mv -f "$f.cap" "$f" || rm -f "$f.cap"
}
max_mb=${LOG_MAX_MB:-64}
for old in "$ROOT"/logs/*.log; do
    if [ -f "$old" ] && [ "$max_mb" -gt 0 ] 2>/dev/null; then
        cap_log "$old" $((max_mb * 1024 * 1024 / 2)) || true
    fi
done

export RECOMP_GAME_FILES="$GAME_FILES"
export RECOMP_HDD_DIR="$ROOT/hdd"
export RECOMP_CONFIG="$ROOT/config/config.toml"
export RECOMP_STDIO_LOG="$log"

# xbox_kernel.log opens in the working directory. The game is exec'd, so
# Steam and a bench see its exit code and signals; the lock (fd 9) stays
# held until it ends.
cd "$ROOT/logs"
# The exe's RUNPATH ($ORIGIN/lib) ranks below LD_LIBRARY_PATH, and Steam
# sets one (its runtime's libraries, an older SDL3 among them): lib/ goes
# first so the bundled builds are the ones loaded.
export LD_LIBRARY_PATH="$HERE/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$HERE/@EXE@" "$@"
