# 原生 Linux 微信多账号方案

运行腾讯官方 Linux 微信，通过 AT-SPI 读取真实朋友圈，用 X11 操作已识别的控件。每个账号使用独立 Linux 用户、桌面、登录目录、状态库和服务，无按号 API 订阅费。

## 所需条件

- Ubuntu 22.04 x86_64，systemd 正在运行，具备 sudo 权限，能访问 Ubuntu 软件源、腾讯官网下载和微信服务。
- 微信 Linux 客户端 4.1.13.29，使用英文界面。部署脚本会下载并校验对应版本，或复用已安装的同版本客户端。
- 一台能通过 SSH 连接服务器并运行浏览器的电脑，以及已登录目标微信账号、可用于扫码和确认的手机。

单账号曾在 2 核、2 GB 服务器上完成短时验证，覆盖真实朋友圈读取、自动点赞和重启去重。部署脚本可准备 1–3 个账号环境，多账号容量和连续 24 小时运行仍待验证。

## 部署

获取[完整源码](../README.md#获取源码)后，在服务器的项目根目录运行。数字代表准备几个独立账号环境。

```bash
sudo bash native/deploy.sh 1
sudo /opt/wechat-moments-native/native/manage.sh desktop 1
```

脚本安装最小图形环境、辅助功能组件、腾讯官方客户端和两个 systemd 服务模板。无需 Binder 或 KVM。微信下载固定校验已验证安装包的 SHA-256；官方下载链接更新后若校验失败，脚本会停止。已安装其他版本时保留原版本并停止，需重新验证后适配。

重跑部署会停止所选账号的点赞进程，保留配置、登录目录和去重记录，不自动启动点赞。更新请从新包单独解压的目录执行部署。

| 账号 | Linux 用户 | 桌面服务 | 点赞服务 | 本机网页端口 |
|---|---|---|---|---|
| 1 | wechatlinux1 | wechat-native@1 | wechat-moments-native@1 | 6080 |
| 2 | wechatlinux2 | wechat-native@2 | wechat-moments-native@2 | 6081 |
| 3 | wechatlinux3 | wechat-native@3 | wechat-moments-native@3 | 6082 |

## 登录微信

桌面网页监听服务器的回环地址。在你的电脑上运行下列命令，换成自己的 SSH 用户和服务器地址，保持终端运行。

```bash
ssh -N -L 127.0.0.1:6080:127.0.0.1:6080 SSH_USER@SERVER_HOST
```

在浏览器打开 `http://127.0.0.1:6080/vnc.html?autoconnect=true&resize=scale`，在远程桌面中扫码登录。将微信界面设为英文，打开 **Moments**，确认能看到动态。第二、第三个账号使用表中对应的端口，分别登录和校验。

手动操作远程桌面前，在服务器运行 `sudo /opt/wechat-moments-native/native/manage.sh view 1` 暂停该账号的点赞进程。客户端重启或登录失效后，微信可能再次要求手机确认。

Windows 上也可用 `open-native-desktop.cmd` 打开画面，用 `start-native-likes.cmd` 恢复点赞。这两个入口依赖 Windows OpenSSH、`wechat-moments` SSH 别名、无交互登录、端口转发，以及 SSH 账号在服务器上直接执行对应管理命令的权限。使用普通 SSH 和 sudo 时，请按上面的通用步骤操作。

## 各账号分别校验和启动

完成第一号登录后，先核对菜单并建立基线。第二号将末尾数字改为 2。

```bash
sudo /opt/wechat-moments-native/native/manage.sh check-menu 1
sudo /opt/wechat-moments-native/native/manage.sh once 1
sudo /opt/wechat-moments-native/native/manage.sh status 1
```

`check-menu` 检查赞或取消赞菜单，首次 `once` 建立历史基线。确认两步成功后再启用真实点赞。

```bash
sudo /opt/wechat-moments-native/native/manage.sh enable-live 1
sudo /opt/wechat-moments-native/native/manage.sh start 1
sudo /opt/wechat-moments-native/native/manage.sh logs 1
```

用测试账号发一条当前账号可见的新动态，在下次扫描后检查微信界面和日志。需要开机启动时，可另行运行 `sudo /opt/wechat-moments-native/native/manage.sh enable 1`。

停止、日志和解除限制暂停：

```bash
sudo /opt/wechat-moments-native/native/manage.sh stop 1
sudo /opt/wechat-moments-native/native/manage.sh logs 1
sudo /opt/wechat-moments-native/native/manage.sh resume 1
```

`stop` 会取消该账号点赞服务的开机启动，但保留客户端和数据。`resume` 用当前界面重新建立观察范围，并跳过积压任务；处理微信提示后再使用。

## 状态和限制

配置、状态库及业务日志位于 `/home/wechatlinuxN/.local/state/wechat-moments/`，微信自身数据位于对应用户的 `.xwechat/`。每个用户只登录一个微信账号。账号目录或与状态库绑定的账号变化时会停止，换号请准备新的独立实例和状态库。

默认每轮结束后等待 120 秒，每轮最多处理 3 条，每个账号滚动 24 小时最多尝试 20 次。额度是项目操作预算，不是微信的安全阈值。账号限制、登录失效或界面无法确认时停止，不能保证免受微信限制。

点击前先在数据库登记 `unconfirmed`，重新读取同一条动态的 Cancel/Unlike 菜单后才记作 `liked`。断线或结果不明时保留待核对状态，重启不重新点击。持久化只保存内容指纹、状态和时间，不保存朋友圈正文或图片。

当前使用作者、正文和媒体数量的内容指纹，结合界面发布时间范围，保存独立且持久化的动态实例 ID。分钟、小时和日期的显示变化不会直接生成新的时间桶 ID，旧版已赞记录保留原 ID。界面没有提供微信服务器的稳定动态 ID；若相同内容的多个实例在粗粒度时间范围内重叠，程序会记录警告并跳过无法唯一识别的条目。超长卡片、未识别时间格式或其他布局需继续适配，无法确认操作位置时停止。手动截图可能含私人内容，不应放入发布包。
