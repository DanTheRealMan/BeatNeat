#!/bin/sh
# BeatNeat's guided installer for Linux and macOS.
#
# Finds uv (or offers to install it from Astral, its official source), gets Python 3.12 through
# uv when it is missing, and starts the guided installer from this folder. Every argument is
# passed on: ./install.sh, ./install.sh --yes, ./install.sh --answers my.json, ./install.sh status.
# Nothing is downloaded without asking, except with --yes (then uv and Python are fetched if
# they are missing).
set -eu

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
assume_yes=0
for argument in "$@"; do
    case "$argument" in
        --yes|-y|--answers|--answers=*) assume_yes=1 ;;
    esac
done

say() { printf '  %s\n' "$*"; }

confirm() {
    if [ "$assume_yes" = 1 ]; then return 0; fi
    if [ ! -t 0 ]; then return 1; fi
    printf '  %s [Y/n] ' "$1"
    read -r answer || return 1
    case "$answer" in ''|y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

find_uv() {
    if command -v uv >/dev/null 2>&1; then command -v uv; return 0; fi
    for candidate in "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
        if [ -x "$candidate" ]; then printf '%s\n' "$candidate"; return 0; fi
    done
    return 1
}

printf '\n  BeatNeat setup\n\n'
if [ "${MP3_CLEANER_SETUP_UV_INSTALLER+x}" = x ] && [ "${BEATNEAT_SETUP_UV_INSTALLER+x}" != x ]; then
    echo 'Change MP3_CLEANER_SETUP_UV_INSTALLER to BEATNEAT_SETUP_UV_INSTALLER and keep its value.' >&2
    exit 2
fi
uv=$(find_uv || true)
if [ -z "$uv" ]; then
    say "BeatNeat installs with uv, a Python package manager from Astral (https://docs.astral.sh/uv/)."
    say "It is not on this computer yet. Its official installer (https://astral.sh/uv/install.sh)"
    say "puts uv in ~/.local/bin."
    if ! confirm "Install uv now?"; then
        say "uv is needed. Install it yourself (https://docs.astral.sh/uv/getting-started/installation/), then run this again."
        exit 2
    fi
    if [ -n "${BEATNEAT_SETUP_UV_INSTALLER:-}" ]; then
        sh "$BEATNEAT_SETUP_UV_INSTALLER"
    elif command -v curl >/dev/null 2>&1; then
        curl -LsSf https://astral.sh/uv/install.sh | sh
    else
        wget -qO- https://astral.sh/uv/install.sh | sh
    fi
    uv=$(find_uv || true)
    if [ -z "$uv" ]; then
        say "uv was installed but cannot be found. Open a new terminal and run this again."
        exit 2
    fi
fi
say "uv: $uv"

python=$("$uv" python find --system 3.12 2>/dev/null | tail -n 1 || true)
if [ -z "$python" ] || [ ! -x "$python" ]; then
    say "BeatNeat runs on Python 3.12. uv can download it (about 30 MB, from Astral's"
    say "python-build-standalone releases) into its own folder, without changing your system."
    if ! confirm "Get Python 3.12 now?"; then exit 2; fi
    "$uv" python install 3.12
    python=$("$uv" python find --system 3.12 | tail -n 1)
fi
say "Python: $python"
printf '\n'

exec "$python" -I -B -c 'import sys;sys.path.insert(0,sys.argv[1]);del sys.argv[1];from beatneat.installer.cli import main;sys.exit(main(sys.argv[1:]))' "$here/src" --uv "$uv" "$@"
