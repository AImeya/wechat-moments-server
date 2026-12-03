#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
COMMAND=${1:-help}
if (($#)); then shift; fi
cd "$ROOT"
as_user() {
  if [[ $(id -un) == wechatmoments ]]; then "$@";
  elif [[ $EUID -eq 0 ]]; then runuser -u wechatmoments -- "$@";
  else printf '请使用 sudo 执行本管理脚本\n' >&2; exit 1; fi
}
python() { as_user "$ROOT/.venv/bin/python" -m moments "$@"; }
case "$COMMAND" in
  start) systemctl enable --now wechat-moments.service; systemctl --no-pager status wechat-moments.service ;;
  stop) systemctl disable --now wechat-moments.service ;;
  restart) systemctl restart wechat-moments.service ;;
  status)
    systemctl --no-pager status wechat-moments.service || true
    python status ;;
  logs) as_user tail -n 100 -F "$ROOT/logs/moments.log" ;;
  open)
    if systemctl is-active --quiet wechat-moments.service; then
      printf '先执行 manage.sh stop，再手动操作设备\n' >&2; exit 1
    fi
    serial=$(as_user "$ROOT/.venv/bin/python" -c 'import json; print(json.load(open("config.json"))["serial"])')
    as_user adb connect "$serial"
    activity=$(as_user adb -s "$serial" shell cmd package resolve-activity --brief \
      -a android.intent.action.MAIN -c android.intent.category.LAUNCHER com.tencent.mm | tr -d '\r' | tail -n 1)
    [[ $activity == com.tencent.mm/* ]] || { printf '未找到微信启动界面\n' >&2; exit 1; }
    as_user adb -s "$serial" shell am start -W -n "$activity" ;;
  doctor|inspect|calibrate|preview|once|run|enable-live|resume) python "$COMMAND" "$@" ;;
  *)
    cat <<'EOF'
sudo ./manage.sh doctor       检查安卓连接
sudo ./manage.sh open         打开已安装的微信
sudo ./manage.sh inspect      导出当前界面的 XML 和截图
sudo ./manage.sh calibrate    按真实控件交互校准
sudo ./manage.sh preview      预览识别到的动态，不建立基线、不点赞
sudo ./manage.sh once         执行一轮；首次仅建立基线
sudo ./manage.sh enable-live  验证配置和已有基线后启用真实点赞
sudo ./manage.sh start        启动服务并设置开机启动
sudo ./manage.sh stop         停止服务并取消开机启动，保留所有数据
sudo ./manage.sh status       查看服务和状态库
sudo ./manage.sh resume       处理微信提示后，重建当前基线并解除限制暂停
sudo ./manage.sh logs         查看日志，Ctrl+C 退出日志查看
EOF
    ;;
esac
