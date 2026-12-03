#!/bin/bash
set -eu
case "${1:-}" in 1|2|3) slot=$1 ;; *) exit 2 ;; esac
command=${2:-run}
export DISPLAY=":$((90 + slot))"
export XAUTHORITY="$HOME/.Xauthority-wechat"
export XDG_RUNTIME_DIR="/run/wechat-native-$slot"
export PYTHONPATH=/opt/wechat-moments-native
export PYTHONDONTWRITEBYTECODE=1
if [ "$command" != status ]; then
    for n in $(seq 1 20); do
        [ -f "$XDG_RUNTIME_DIR/bus-address" ] && break
        sleep .5
    done
    export DBUS_SESSION_BUS_ADDRESS=$(cat "$XDG_RUNTIME_DIR/bus-address")
fi
exec /usr/bin/python3 -m moments.linux_cli --config "$HOME/.local/state/wechat-moments/config.json" "$command"
