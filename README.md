# 微信朋友圈自动点赞服务器项目

在 Linux 服务器上通过微信客户端的界面自动给新朋友圈动态点赞。首次扫描建立历史基线，后续用 SQLite 记录处理状态和去重信息。默认预演，手动启用后才会实际点赞。

| 部署方式 | 环境 | 验证情况 |
| --- | --- | --- |
| [原生 Linux 微信](native/README.md) | Ubuntu 22.04 x86_64、systemd、sudo、微信 4.1.13.29 英文界面 | 已实测单账号登录、自动点赞和重启去重 |
| 安卓微信 | Ubuntu 22.04/24.04 或 Debian 12/13、Python 3.10+、systemd、sudo、官方微信 APK、redroid 或可通过 ADB 访问的安卓设备 | 已验证部署脚本、校准与模拟测试。微信登录后的端到端流程仍待实测 |

## 获取源码

```bash
git clone https://github.com/AImeya/wechat-moments-server.git
cd wechat-moments-server
```

也可在 GitHub 仓库选择 **Code → Download ZIP**，解压后从项目根目录运行部署命令。使用原生 Linux 微信时，请按[部署与登录指南](native/README.md)操作。以下为安卓方案。

## 1. 服务器条件

- 一键部署支持 Ubuntu 22.04 / 24.04、Debian 12 / 13，Python 3.10+，systemd 正在运行，有 sudo/root 权限。
- 本机运行 redroid 时，宿主内核必须支持 Android Binder，并允许 Docker 特权容器。脚本只加载已有模块，不自动更换或编译内核。容器中通过 memfd 替代 ashmem。该路线不依赖 `/dev/kvm`。
- systemd-nspawn 等容器中的 Ubuntu 版本和 root 身份，无法证明宿主内核符合条件。宿主未启用 Binder 且平台不提供宿主配置权限时，请采用下文的外接安卓方式，或使用可管理内核的完整虚拟机。外接安卓方式只在本机安装 Python 服务和 ADB，跳过本机 Docker 和 Binder 检查。
- redroid 官方镜像支持 amd64 和 arm64。具体微信 APK 的 ABI、原生桥接和运行兼容性必须在目标服务器验证；仅有容器成功启动还不等于微信可用。
- 项目尚未测得最低 CPU、内存和磁盘配置。先在现有设备试运行单个安卓实例，也可将 2 核、4 GB 作为待验证的试运行配置，再根据实际占用决定是否升级。早先建议的 4 核、8 GB 和 30 GB 可用磁盘属于容量预留，脚本不会将这些数值作为部署门槛。应检查实际可用内存和目标分区剩余空间。
- 能访问 Docker 镜像仓库、Python 包源以及微信实际登录/内容服务。若下载不通，使用你已验证的镜像源；项目不会自动替换为未知镜像。
- 准备从微信官方渠道获取的安卓 APK；项目不打包微信安装包和账号数据。

redroid 容器按照其官方部署方式需要 `--privileged`。仅在你管理的独立主机上部署。ADB 只绑定服务器回环地址 `127.0.0.1:5555`，远程操作使用 SSH 隧道。

依据：[redroid 官方部署与宿主要求](https://github.com/remote-android/redroid-doc)、[uiautomator2 官方文档](https://github.com/openatx/uiautomator2)。

## 2. 一键部署

将整个项目和官方 APK 上传到服务器，在项目目录执行：

```bash
bash deploy.sh --check
sudo bash deploy.sh --apk /绝对路径/weixin.apk
```

脚本会检查系统及 Binder、安装依赖、创建服务用户 `wechatmoments`、建立 Python 虚拟环境、启动安卓容器、等待安卓上线、安装 APK，并注册 systemd 服务。**完成安装后暂不启动点赞进程**，因为还需要完成下面的登录、校准和基线步骤。

`--check` 会在发行版不支持、缺少 systemd 或无法确认本机 Binder 支持时返回非零状态。使用外接安卓时可运行 `bash deploy.sh --check --device IP:PORT` 做宿主预检，设备连通性在部署时验证。

安装位置固定为 `/opt/wechat-moments`。重新执行部署会停止本项目点赞服务，复用已安装环境、现有安卓容器、微信登录数据及配置。更新完成后手动检查并启动。脚本不会重置状态库或自动替换现有安卓镜像。

升级旧安装时请从**新包单独解压的目录**执行 `sudo bash deploy.sh`，已有外接设备则带上原来的 `--device`。升级会保护供 sudo 调用的管理脚本，并使用服务账户安装 Python 依赖。旧配置缺少 `max_attempts_per_24h` 时自动采用 20，原有每轮上限继续生效。

若已经有可用的远程安卓实例，直接部署 Python 服务而跳过本机 Docker/Binder：

```bash
sudo bash deploy.sh --device 127.0.0.1:15555 --apk /绝对路径/weixin.apk
```

这个地址应当是现有的内网连接或你自行建立的 SSH 隧道。ADB 必须能访问并已授权。已有 config.json 时，部署命令的设备地址需与配置一致。

## 3. 登录微信

在自己的电脑安装官方 [scrcpy](https://github.com/Genymobile/scrcpy)，它附带或依赖 ADB。以下命令适用于服务器上的 redroid。使用外接设备时，通过该设备的控制方式打开微信，或转发服务器可达的 ADB 端点。

在 x86_64 redroid 12 的测试中，微信 8.0.80 在 ARM 转译层中止。8.0.34 ARM64 版可打开登录页，但曾出现无响应。部署到新环境时应先验证 APK 与设备的兼容性。

先在自己电脑的一个终端建立隧道，保持该窗口运行：

```bash
ssh -N -L 15555:127.0.0.1:5555 你的SSH用户@服务器地址
```

在自己电脑的另一个终端执行：

```bash
adb connect 127.0.0.1:15555
scrcpy -s 127.0.0.1:15555
```

你会看到云端安卓界面，手动打开微信并完成登录、设备验证，再进入“发现 → 朋友圈”。初次验证或后续登录失效时可能仍需要人工参与；项目的目标是不依赖实体手机长期在线，不承诺永远无需账号验证。

也可以在服务器执行下面命令打开已安装的微信：

```bash
sudo /opt/wechat-moments/manage.sh doctor
sudo /opt/wechat-moments/manage.sh open
```

服务用户与自己的电脑可能各自进行 ADB 连接，Android 如出现授权提示，由你在设备画面确认。手动操作设备前，先停止点赞服务，避免与脚本争抢同一界面。

## 4. 按真实界面校准

微信版本的控件 ID 可能变化，本项目没有填入未经实测的微信控件 ID。校准器从你当前设备的实际 XML 创建 profile.json，不使用固定屏幕坐标。

在服务器终端运行，同时保持自己电脑上的 scrcpy 画面可操作：

```bash
sudo /opt/wechat-moments/manage.sh calibrate
```

按终端编号依次选择：

1. 一条完整可见动态右侧的评论/更多按钮。
2. 只包含这一条动态的卡片容器，以及承载所有动态的可滚动列表。
3. 卡片内的作者昵称、正文控件；不要选相对时间、点赞名单或评论内容。
4. 若需要识别照片，选择静态照片缩略图；不要选头像、视频播放帧、加载动画。
5. 手动打开一条未点赞动态的菜单，选择其中的“赞”和“评论”控件。
6. 手动打开一条已点赞动态的菜单，选择“取消/取消赞”控件；校准程序不会点击它。

校准需同时准备一条已点赞及一条未点赞的可见动态。界面按钮支持中文“赞/取消/取消赞/评论”和英文“Like/Unlike/Comment”；其他语言需要相应适配。朋友圈标题支持“朋友圈/Moments”。如果界面没有暴露完整 UI 树，校准会失败，需要针对该版本增加识别适配；当前没有 OCR 兜底。

```bash
sudo /opt/wechat-moments/manage.sh preview
```

检查输出中的作者和正文，确认多个作者、多种内容卡片都识别正确。照片缩略图参与指纹时要求其完全加载且完整可见。校准器针对所选样本生成结构；其他卡片布局有差异时需按 `inspect` 导出的 XML 调整 XPath，并再次 preview。

```bash
sudo /opt/wechat-moments/manage.sh inspect
```

此命令复用 `artifacts/inspect.xml`、`inspect.png`、`inspect-nodes.txt` 三个文件，不持续积累截图。它们可能含朋友圈内容，保留在服务器本地。

## 5. 建立基线并启动

先运行一轮，建立历史基线：

```bash
sudo /opt/wechat-moments/manage.sh once
sudo /opt/wechat-moments/manage.sh status
```

默认 `dry_run=true`。继续运行 once 可以检查新动态是否进入 pending；此时不会执行点赞，也不会把 pending 当作已完成。

确认识别正确后启用真实点赞并常驻运行：

```bash
sudo /opt/wechat-moments/manage.sh enable-live
sudo /opt/wechat-moments/manage.sh start
sudo /opt/wechat-moments/manage.sh logs
```

`enable-live` 会检查已有基线及当前界面，再把 dry_run 改为 false。此后处理从建立基线起记录的 pending。首次部署不可能绕过微信登录和界面校准直接开始可靠点赞。

停止服务并取消下次开机自动启动：

```bash
sudo /opt/wechat-moments/manage.sh stop
```

这个操作保留微信和去重数据，安卓容器仍在线以保留登录环境。若也要暂停本项目安卓实例：

```bash
sudo docker stop wechat-moments-android
```

再次使用时先 `sudo docker start wechat-moments-android`，确认设备可用及朋友圈界面正常，再启动服务。Docker 的 unless-stopped 策略不会在你手动停止后擅自恢复它。

## 6. 运行行为和边界

- `config.json` 中可调整 poll_seconds、max_pages、max_likes_per_cycle 等。改完后执行 `manage.sh restart`，运行进程不会热加载配置。
- 首次扫描到的完整动态仅作历史基线。后续扫描必须包含至少一个已经记录的锚点，只把第一个锚点前面的未知内容作为新动态；锚点后未知的历史内容不补赞。
- 每轮最多扫描 max_pages 次，页面之间保留重叠。扫描不到原锚点会跳过整轮点赞并记录警告，不会自行重建基线。长时间离线或动态量太大时，增加 max_pages 并重启；这样可以继续寻找旧锚点。
- 每个待处理动态点击前重新定位，从当前 XML 获取坐标。菜单必须同时识别到唯一的“赞/取消赞”及同一弹出容器中的“评论”；只会点击语义为“赞/Like”的按钮。
- 点赞前核对菜单下方的动态和按钮位置。操作系统未向自动化工具暴露菜单下方卡片的微信版本会暂停，需实测适配。点击之前先在数据库中记作 `unconfirmed`，重新打开同一动态并读到“取消/Unlike”后才记作 `liked`。中途断线、进程退出或结果不明确时保留 `unconfirmed` 供人工核对，该指纹以后跳过。原本已赞单独计作 `already_liked`。
- 新安装默认一轮最多处理 3 条，`max_attempts_per_24h` 默认将同一状态库最近 24 小时的点赞尝试限为 20 次。配额用尽后暂停刷新，名额释放后继续。这个数值仅是项目的操作预算；微信仍可能要求验证或限制账号。保留状态库才能保留额度记录。
- 看到能识别的“操作过于频繁”“安全验证”等界面提示时，会保存暂停原因并退出。重启或重启服务器后仍会暂停。执行 `sudo /opt/wechat-moments/manage.sh status` 可查看原因、额度及待核对数量。手动在微信内处理提示并恢复到朋友圈后，执行 `sudo /opt/wechat-moments/manage.sh resume`，成功后再 `start`。恢复时重新记录当前动态，并将先前未执行的 pending 标记为 skipped，避免集中补赞。只有实际暴露在安卓控件树中的已知提示可被专门识别。
- 没有积压任务时，扫描到首条历史动态即结束翻页。目标卡片已在屏幕上时直接读取当前卡片。
- UI 不可识别、微信不在前台、菜单未关闭等情况会退出并要求人工处理，systemd 不对退出码 3 自动循环重启；通信类错误最多重试三次。重试不会清空基线。
- 指纹默认基于作者、正文、所选静态媒体；不包含相对时间、坐标、点赞列表。若 UI 暴露真正稳定的动态 ID，可手工设置 profile.json 的 id_xpath 优先使用它。
- **没有稳定动态 ID 时，作者和内容完全相同的不同帖子可能被合并而漏赞。** 媒体未加载、视频帧变化、正文布局变化也会影响指纹；须先验证对应内容类型。没有可识别正文且未配置媒体/ID 的帖子，以及始终无法完整进入屏幕的超长动态，会跳过。项目不承诺所有微信内容类型都能无适配处理。
- 切换微信账号或修改影响指纹的 profile 时，使用单独的 database 路径重新建立基线。项目对设备/profile 改动有校验，会保留原库并停止；没有删除或重置状态库的管理命令。
- “新动态”是相对基线和界面观测而言，并非读取微信服务器的精确发布时间。出现重新排序或隐藏后重新出现的内容时，UI 方案不能提供服务器事件流级别的严格保证。

## 7. 文件和日志

| 内容 | 默认路径 |
|---|---|
| 程序和虚拟环境 | `/opt/wechat-moments/` |
| 配置、界面配置 | `config.json`、`profile.json` |
| 状态库 | `data/state.sqlite3` |
| 进程互斥锁 | `data/worker.lock` |
| 业务日志 | `logs/moments.log`，单份 2 MiB，最多当前文件加 4 份备份 |
| 安卓启动失败记录 | `logs/android-boot.current.log` |
| 实际安卓镜像 ID | `logs/android-image-id.current.txt` |
| 微信及安卓持久化数据 | `/var/lib/wechat-moments/android/` |
| ADB 用户目录 | `/var/lib/wechat-moments/` |
| 服务 | `wechat-moments.service` |

业务状态库只存内容指纹、处理状态和时间，不保存作者/正文。preview 输出及手动 inspect 文件包含内容，按需要保留。

一键脚本只管理本项目命名的服务和带项目标签的安卓容器。没有卸载/清空数据脚本，避免误删微信登录数据。原始 APK 也不由安装脚本清理。

## 8. 开发验证

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
bash -n deploy.sh
bash -n manage.sh
```

`tests/` 使用人工构造的 Android 界面和模拟设备，覆盖首次基线、去重、预演、菜单校验、点击后失联、滚动 24 小时上限、限制提示和人工恢复。真实环境验收应依次核对首次不补赞、一条新动态点赞成功、已赞动态保持原样、重启去重和三个连续检查周期，再观察长期运行表现。

安卓镜像启动、微信 APK 安装、账号登录和真实朋友圈识别仍需在目标环境实测。

## 许可证

本项目公开源码，采用 [PolyForm Noncommercial License 1.0.0](LICENSE)。使用、修改和分发须遵守许可条款，商业用途须另行取得授权。适用范围和特别条款以许可证原文为准。微信客户端、redroid、scrcpy 等第三方软件适用各自的许可证。
