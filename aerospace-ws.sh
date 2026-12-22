#!/bin/bash
# Сериализуем хоткеи, установку и callbacks через lockf.
set -euo pipefail
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
dir=$(cd -- "$(dirname -- "$0")" && pwd)
prefix=${0##*/}
prefix=${prefix%%aerospace-ws.sh}
if [ "${1:-}" != layout ] && [ -z "${AEROSPACE_WS_LOCKED:-}" ]; then
    state="${XDG_STATE_HOME:-$HOME/.local/state}/aerospace"
    mkdir -p "$state"
    case "${1:-}" in
        move|adjacent|to-monitor)
            if [ -z "${AEROSPACE_WINDOW_ID:-}" ]; then
                unset AEROSPACE_WORKSPACE
                if ! AEROSPACE_WINDOW_ID=$(aerospace list-windows --focused --format '%{window-id}' 2>"$state/error.log") || [ -z "$AEROSPACE_WINDOW_ID" ]; then
                    msg=$(tr '\n' ' ' < "$state/error.log" 2>/dev/null || true)
                    msg=${msg:-Нет активного окна для переноса}
                    printf '%s %s: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" "$msg" > "$state/error.log"
                    echo "$msg" >&2
                    exit 1
                fi
                rm -f "$state/error.log"
                export AEROSPACE_WINDOW_ID
            fi
            ;;
    esac
    export AEROSPACE_WS_LOCKED=1
    exec lockf -k -s -t 15 "$state/lock" /bin/bash "$0" "$@"
fi
exec python3 "$dir/${prefix}aerospace-layout.py" "$@"
