#!/usr/bin/env bash
set -euo pipefail
umask 027

SOURCE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
INSTALL_DIR=/opt/wechat-moments
CONTAINER=wechat-moments-android
IMAGE=redroid/redroid:12.0.0-latest
DEVICE=127.0.0.1:5555
APK=
CHECK_ONLY=0
EXTERNAL_DEVICE=0

die() { printf '错误：%s\n' "$*" >&2; exit 1; }
usage() {
  cat <<'EOF'
Ubuntu 22.04/24.04、Debian 12/13，root 执行；需要 systemd。
  bash deploy.sh --check                         只检查宿主环境
  sudo bash deploy.sh --apk /绝对路径/weixin.apk  部署本机安卓和程序
  sudo bash deploy.sh --device IP:PORT            使用已经可连接的安卓实例
  sudo bash deploy.sh                            重新部署代码，保留配置和登录数据
可选：--image redroid/redroid:标签或@sha256:摘要
首次安装完成后，需要手动登录、校准、建立基线，再启动点赞服务。
EOF
}
while (($#)); do
  case "$1" in
    --check) CHECK_ONLY=1; shift ;;
    --device) [[ $# -ge 2 ]] || die '--device 缺少参数'; DEVICE=$2; EXTERNAL_DEVICE=1; shift 2 ;;
    --apk) [[ $# -ge 2 ]] || die '--apk 缺少参数'; APK=$2; shift 2 ;;
    --image) [[ $# -ge 2 ]] || die '--image 缺少参数'; IMAGE=$2; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "未知参数：$1" ;;
  esac
done
[[ $(uname -s) == Linux ]] || die '本脚本需要在目标 Linux 服务器执行'
[[ -r /etc/os-release ]] || die '缺少 /etc/os-release'
# shellcheck source=/dev/null
. /etc/os-release
printf '系统：%s\n架构：%s\n' "$PRETTY_NAME" "$(uname -m)"
free -h
df -h "$SOURCE_DIR"
case "$ID:${VERSION_ID:-}" in
  ubuntu:22.04|ubuntu:24.04|debian:12|debian:13) ;;
  *) die '一键安装仅支持 Ubuntu 22.04/24.04、Debian 12/13' ;;
esac
[[ -d /run/systemd/system ]] || die '当前不是可用的 systemd 宿主机；请使用完整云主机'
if (( EXTERNAL_DEVICE )); then
  printf '外接安卓模式，跳过本机 Binder 检查\n'
elif [[ -e /dev/binder || -e /dev/binderfs/binder || -d /sys/module/binder_linux ]]; then
  printf 'Binder：已检测到\n'
elif (( CHECK_ONLY )); then
  module_dir="/lib/modules/$(uname -r)"
  if { command -v modinfo >/dev/null && modinfo binder_linux >/dev/null 2>&1; } ||
      [[ -n $(find "$module_dir" -name 'binder_linux.ko*' -print -quit 2>/dev/null) ]]; then
    printf 'Binder：找到模块文件，部署时将尝试加载\n'
  else
    die '未确认本机内核可用 Binder；请核实内核支持，或以 --check --device IP:PORT 检查外接安卓模式'
  fi
else
  printf 'Binder：未加载；安装时将尝试加载宿主机已有的 binder_linux 模块\n'
fi
if ((CHECK_ONLY)); then
  command -v docker || true
  command -v adb || true
  command -v python3 || true
  printf '宿主条件预检完成。安卓启动、ADB 连接与微信登录仍需实测。\n'
  exit 0
fi
[[ $EUID -eq 0 ]] || die '请使用 sudo bash deploy.sh 执行部署'
[[ ! -L "$INSTALL_DIR" ]] || die "$INSTALL_DIR 是符号链接，请先核实安装位置"
if [[ -n $APK ]]; then
  APK=$(realpath -- "$APK")
  [[ -f $APK ]] || die "APK 文件不存在：$APK"
fi
if (( ! EXTERNAL_DEVICE )); then
  if ! command -v modprobe >/dev/null; then
    apt-get update
    apt-get install -y kmod
  fi
  if [[ ! -e /dev/binder && ! -e /dev/binderfs/binder && ! -d /sys/module/binder_linux ]]; then
    modprobe binder_linux devices=binder,hwbinder,vndbinder || die '宿主内核没有可用 Binder。换支持 Binder 的云主机/内核，或用 --device 连接已有安卓实例；不会尝试编译内核'
  fi
  [[ -e /dev/binder || -e /dev/binderfs/binder || -d /sys/module/binder_linux ]] || die 'Binder 检测仍未通过'
fi
apt-get update
packages=(python3 python3-venv adb ca-certificates)
if (( ! EXTERNAL_DEVICE )) && ! command -v docker >/dev/null; then packages+=(docker.io); fi
apt-get install -y "${packages[@]}"
python3 -I -c 'import sys; assert sys.version_info >= (3, 10), "需要 Python 3.10+"'

# Stop only the worker this project owns, before changing its code or venv.
if systemctl is-active --quiet wechat-moments.service; then systemctl stop wechat-moments.service; fi
if ! id wechatmoments >/dev/null 2>&1; then
  useradd --system --user-group --create-home --home-dir /var/lib/wechat-moments --shell /usr/sbin/nologin wechatmoments
fi
# Keep the administrative scripts protected, while allowing the worker to
# atomically replace its own config/profile files in the same directory.
install -d -o root -g wechatmoments -m 1770 "$INSTALL_DIR"
as_worker() { runuser -u wechatmoments -- "$@"; }
as_worker mkdir -p "$INSTALL_DIR/data" "$INSTALL_DIR/logs" "$INSTALL_DIR/artifacts"
if [[ $SOURCE_DIR != "$INSTALL_DIR" ]]; then
  for file in manage.sh deploy.sh; do
    stage=$(mktemp "$INSTALL_DIR/.admin-XXXXXXXX")
    install -m 0755 "$SOURCE_DIR/$file" "$stage"
    mv -Tf -- "$stage" "$INSTALL_DIR/$file"
  done
  tar -C "$SOURCE_DIR" -cf - moments requirements.txt config.example.json README.md |
    as_worker tar -C "$INSTALL_DIR" --no-same-owner -xf -
else
  for file in deploy.sh manage.sh; do
    [[ ! -L "$INSTALL_DIR/$file" && $(stat -c '%u:%a' "$INSTALL_DIR/$file") == 0:755 ]] ||
      die '请从单独解压的新版发布目录升级旧安装'
  done
fi
if [[ ! -f "$INSTALL_DIR/config.json" ]]; then
  as_worker cp "$INSTALL_DIR/config.example.json" "$INSTALL_DIR/config.json"
  as_worker python3 -I - "$INSTALL_DIR/config.json" "$DEVICE" <<'PY'
import json, pathlib, sys
p = pathlib.Path(sys.argv[1])
d = json.loads(p.read_text())
d['serial'] = sys.argv[2]
p.write_text(json.dumps(d, ensure_ascii=False, indent=2) + '\n')
PY
else
  stored_device=$(as_worker python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["serial"])' "$INSTALL_DIR/config.json")
  [[ $stored_device == "$DEVICE" ]] || die "现有设备为 $stored_device；请带相同 --device 参数部署，或先备份并调整配置"
fi
if [[ ! -d "$INSTALL_DIR/.venv" ]]; then as_worker python3 -I -m venv "$INSTALL_DIR/.venv"; fi
as_worker "$INSTALL_DIR/.venv/bin/python" -m pip install -r "$INSTALL_DIR/requirements.txt"

if (( ! EXTERNAL_DEVICE )); then
  systemctl enable --now docker
  if docker container inspect "$CONTAINER" >/dev/null 2>&1; then
    owner=$(docker inspect -f '{{ index .Config.Labels "org.wechat-moments.owner" }}' "$CONTAINER")
    [[ $owner == wechat-moments-server ]] || die '同名 Docker 容器不属于本项目，未修改它'
    docker start "$CONTAINER" >/dev/null
  else
    [[ ! -L /var/lib/wechat-moments ]] || die '服务账户的主目录是符号链接，请核实'
    install -d -o root -g wechatmoments -m 1750 /var/lib/wechat-moments
    [[ ! -L /var/lib/wechat-moments/android ]] || die '安卓数据目录是符号链接，请核实'
    mkdir -p /var/lib/wechat-moments/android
    chown root:root /var/lib/wechat-moments/android
    chmod 1770 /var/lib/wechat-moments
    docker run -d --name "$CONTAINER" --restart unless-stopped \
      --label org.wechat-moments.owner=wechat-moments-server \
      --log-opt max-size=10m --log-opt max-file=3 \
      --privileged -p 127.0.0.1:5555:5555 \
      -v /var/lib/wechat-moments/android:/data \
      "$IMAGE" \
      androidboot.use_memfd=true androidboot.redroid_gpu_mode=guest \
      androidboot.redroid_width=720 androidboot.redroid_height=1280 \
      androidboot.redroid_dpi=320 \
      androidboot.redroid_net_ndns=2 \
      androidboot.redroid_net_dns1=223.5.5.5 androidboot.redroid_net_dns2=119.29.29.29
  fi
  docker inspect -f '{{.Image}}' "$CONTAINER" | as_worker tee "$INSTALL_DIR/logs/android-image-id.current.txt" >/dev/null
fi

# Use the same service identity for ADB pairing keys and Python UI automation.
ready=0
for ((attempt=1; attempt<=60; attempt++)); do
  runuser -u wechatmoments -- adb connect "$DEVICE" >/dev/null 2>&1 || true
  boot=$(runuser -u wechatmoments -- adb -s "$DEVICE" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r\n') || true
  if [[ $boot == 1 ]]; then ready=1; break; fi
  sleep 3
done
if (( ! ready )); then
  if (( ! EXTERNAL_DEVICE )); then docker logs --tail 120 "$CONTAINER" 2>&1 | as_worker tee "$INSTALL_DIR/logs/android-boot.current.log" >/dev/null; fi
  die "安卓连接或启动超时；检查设备地址、授权和容器日志"
fi
if [[ -n $APK ]]; then
  # Read through stdin: the service user need not access root's upload directory.
  apk_size=$(stat -c '%s' -- "$APK")
  runuser -u wechatmoments -- adb -s "$DEVICE" shell pm install -r -S "$apk_size" < "$APK" | as_worker tee "$INSTALL_DIR/logs/apk-install.current.log"
  as_worker grep -q '^Success' "$INSTALL_DIR/logs/apk-install.current.log" || die 'APK 安装未成功，请查看 apk-install.current.log'
fi
cat > /etc/systemd/system/wechat-moments.service <<'UNIT'
[Unit]
Description=WeChat Moments new-post liker
Wants=network-online.target
After=network-online.target
StartLimitIntervalSec=300
StartLimitBurst=3

[Service]
Type=simple
User=wechatmoments
Group=wechatmoments
WorkingDirectory=/opt/wechat-moments
Environment=HOME=/var/lib/wechat-moments
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=/opt/wechat-moments/.venv/bin/python -m moments run
Restart=on-failure
RestartPreventExitStatus=3
RestartSec=15
TimeoutStopSec=90
UMask=0077

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
printf '\n部署完成。现有配置、微信数据和状态库已保留。点赞服务尚未启动。\n'
printf '下一步请看 %s/README.md 的登录和校准步骤。\n' "$INSTALL_DIR"
printf '检查设备：sudo %s/manage.sh doctor\n' "$INSTALL_DIR"
