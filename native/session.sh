#!/bin/bash
set -eu
case "${1:-}" in 1|2|3) slot=$1 ;; *) exit 2 ;; esac
umask 077
export DISPLAY=":$((90 + slot))"
export XAUTHORITY="$HOME/.Xauthority-wechat"
export QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1
export QT_ACCESSIBILITY=1
state="$HOME/.local/state/wechat-desktop"
mkdir -p "$state"
printf '%s\n' "$DBUS_SESSION_BUS_ADDRESS" > "$XDG_RUNTIME_DIR/bus-address"
cookie=$(python3 -c 'import secrets; print(secrets.token_hex(16))')
xauth -f "$XAUTHORITY" add "$DISPLAY" . "$cookie"
unset cookie
Xvfb "$DISPLAY" -screen 0 1280x800x24 -dpi 96 -nolisten tcp -auth "$XAUTHORITY" > "$state/xvfb.log" 2>&1 &
xpid=$!
for n in $(seq 1 20); do
    xdotool getdisplaygeometry >/dev/null 2>&1 && break
    kill -0 "$xpid"
    sleep .2
done
openbox > "$state/openbox.log" 2>&1 &
gdbus call --session --dest org.a11y.Bus --object-path /org/a11y/bus --method org.freedesktop.DBus.Properties.Set org.a11y.Status IsEnabled '<true>'
gdbus call --session --dest org.a11y.Bus --object-path /org/a11y/bus --method org.freedesktop.DBus.Properties.Set org.a11y.Status ScreenReaderEnabled '<true>'
x11vnc -quiet -display "$DISPLAY" -auth "$XAUTHORITY" -localhost -rfbport "$((5900 + slot))" -forever -shared -nopw &
websockify --web=/usr/share/novnc "127.0.0.1:$((6079 + slot))" "127.0.0.1:$((5900 + slot))" &
exec /usr/bin/wechat
