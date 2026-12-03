#!/bin/bash
set -eu
action=${1:-status}
case "${2:-}" in 1|2|3) slot=$2 ;; *) echo 'Usage: sudo native/manage.sh COMMAND 1|2|3' >&2; exit 2 ;; esac
[ "$(id -u)" -eq 0 ] || { echo 'Please run with sudo' >&2; exit 2; }
desktop="wechat-native@$slot.service"
worker="wechat-moments-native@$slot.service"
case "$action" in
    desktop) systemctl start "$desktop" ;;
    view) systemctl stop "$worker"; systemctl start "$desktop" ;;
    start)
        systemctl start "$worker"
        sleep 2
        if ! systemctl is-active --quiet "$worker"; then
            journalctl -u "$worker" -n 15 --no-pager
            exit 3
        fi
        runuser -u "wechatlinux$slot" -- /opt/wechat-moments-native/native/worker.sh "$slot" status
        ;;
    stop) systemctl disable --now "$worker" ;;
    enable) systemctl enable "$desktop" "$worker" ;;
    logs) journalctl -u "$worker" -n 50 --no-pager ;;
    status|preview|check-menu|once|enable-live|resume)
        if systemctl is-active --quiet "$worker"; then
            if [ "$action" = status ]; then
                systemctl show "$desktop" "$worker" -p Id -p ActiveState -p MemoryCurrent
            else
                echo 'Stop this account worker before manual inspection' >&2
                exit 3
            fi
        fi
        runuser -u "wechatlinux$slot" -- /opt/wechat-moments-native/native/worker.sh "$slot" "$action"
        ;;
    *) echo 'Commands: desktop view status preview check-menu once enable-live resume start stop enable logs' >&2; exit 2 ;;
esac
