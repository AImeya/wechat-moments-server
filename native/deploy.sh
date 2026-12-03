#!/bin/bash
set -eu
case "${1:-2}" in 1|2|3) accounts=${1:-2} ;; *) echo 'Usage: sudo bash native/deploy.sh 1|2|3' >&2; exit 2 ;; esac
[ "$(id -u)" -eq 0 ] || { echo 'Please run with sudo' >&2; exit 2; }
. /etc/os-release
if [ "$ID:$VERSION_ID:$(uname -m)" != ubuntu:22.04:x86_64 ]; then
    echo 'This native deployment has been verified only on Ubuntu 22.04 x86_64' >&2
    exit 2
fi
source_dir=$(cd "$(dirname "$0")/.." && pwd -P)
app=/opt/wechat-moments-native
[ ! -L "$app" ] || { echo 'Installation directory must not be a symlink' >&2; exit 2; }
for slot in $(seq 1 "$accounts"); do
    systemctl stop "wechat-moments-native@$slot.service" 2>/dev/null || true
done
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends xvfb openbox xauth x11-utils xdotool x11vnc novnc websockify dbus-x11 fonts-noto-cjk python3-pyatspi python3-pil python3-lxml libegl1 libwayland-client0 libasound2 libgbm1 libgtk-3-0 libpulse0 libpulse-mainloop-glib0 curl ca-certificates
version=$(dpkg-query -W -f='${Version}' wechat 2>/dev/null || true)
if [ "$version" != 4.1.13.29 ]; then
    if [ -n "$version" ]; then
        echo 'Existing Weixin version differs; preserve it and verify compatibility first' >&2
        exit 3
    fi
    install -d -m 755 "$app/download"
    package="$app/download/WeChatLinux_x86_64.deb"
    curl -L --fail --retry 2 --connect-timeout 10 --max-time 300 -o "$package" https://dldir1v6.qq.com/weixin/Universal/Linux/WeChatLinux_x86_64.deb
    echo "d5b21c6e21186a58b2c2fd41712a4ef90f9452735931a6b8500e85c5b0913b0b  $package" | sha256sum -c -
    apt-get install -y --no-install-recommends "$package"
fi
install -d -m 755 "$app/moments" "$app/native"
if [ "$source_dir" != "$app" ]; then
    install -m 644 "$source_dir"/moments/*.py "$app/moments/"
    install -m 644 "$source_dir/native/config.example.json" "$app/native/"
    install -m 644 "$source_dir/native/README.md" "$app/native/"
    install -m 644 "$source_dir"/native/*@.service "$app/native/"
    install -m 755 "$source_dir"/native/*.sh "$app/native/"
fi
install -m 644 "$app"/native/*@.service /etc/systemd/system/
for slot in $(seq 1 "$accounts"); do
    user="wechatlinux$slot"
    if ! id "$user" >/dev/null 2>&1; then
        useradd --create-home --shell /usr/sbin/nologin "$user"
    fi
    state="/home/$user/.local/state/wechat-moments"
    install -d -o "$user" -g "$user" -m 700 "/home/$user/.local" "/home/$user/.local/state" "$state"
    if [ ! -f "$state/config.json" ]; then
        install -o "$user" -g "$user" -m 600 "$source_dir/native/config.example.json" "$state/config.json"
    fi
done
systemctl daemon-reload
printf 'Installed %s independent account environments. Existing login data and state were preserved.\n' "$accounts"
printf 'Start each desktop, complete login, check-menu, then once to establish baseline. Workers remain stopped.\n'
