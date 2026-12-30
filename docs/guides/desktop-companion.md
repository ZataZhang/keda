# 桌面 App（macOS 菜单栏 / Windows 系统托盘）与独立桌面窗口

macOS 上优先使用 KedaCode 菜单栏 App：顶部常驻图标，点击后展开任务状态；点「固定悬浮」  
可切换成独立置顶窗口。Windows 上运行同一个 Tauri App：图标常驻系统托盘，点击展开同一块  
状态面板，同样支持固定悬浮、系统通知与登录自启。网页看板里的「开启独立窗口」仍保留  
pywebview 路径，适合临时开窗，它本身不会创建菜单栏/托盘图标。

两种窗口都加载 Console 的精简页面 `{console_origin}/app/companion/`，读与 Web 看板完全相同的  
本机 API；不新增任务数据源，窗口退出也不影响浏览器看板。

## 菜单栏 App（macOS）

应用图标采用黑色底与浅灰色的抽象钟表符号：圆角方形表盘在右上方开口，内部保留独立的折角指针。  
菜单栏使用同一符号的透明底单色模板，随 macOS 深浅主题适配；单独收紧留白并加粗笔画，确保小尺寸可辨认。  
矢量源位于 `desktop/src-tauri/icons/keda.svg` 和 `menubar.svg`；修改后使用 `pnpm --dir desktop exec tauri icon`  
在临时目录生成图标，仅将配置引用的 `32x32.png`、`128x128.png`、`128x128@2x.png`、`icon.png`、  
`icon.icns`、`icon.ico` 同步回源码目录。菜单栏 PNG 使用 36×36 像素；Windows 打包读取  
`icon.ico`，托盘图标使用 `128x128@2x.png`。不保留当前未使用的 Android、iOS 图标。

同一份 `keda.svg` 也是项目图标的唯一矢量源：README 顶部 hero、Console favicon（`frontend-admin/public/images`）、  
文档站 logo（`docs/assets/brand/keda.svg`，由 `mkdocs.yml` 的 `theme.logo`/`theme.favicon` 引用）与  
Console 前端站点（`frontend-public/app/icon.svg`、`favicon.ico`）都从它派生。修改图标时需一并同步这些副本并重新生成 PNG/ICO。

### 构建与安装

用户可通过 `uv tool install kedacode` 安装 CLI；首次在 macOS 交互式终端运行 `kc` 时，可选择下载与 CLI 版本和 CPU 架构匹配的菜单栏 App。也可稍后运行：

```bash
kc desktop install
```

安装器校验同一 GitHub Release 的 `SHA256SUMS`，并将 App 安装或升级到 `~/Applications/KedaCode.app`。CLI 仍由原安装器（例如 `uv`）管理；菜单栏 App 不会另装一份 CLI。安装后需从 Finder 打开该 App，菜单栏图标才会出现。首次交互提示只出现一次；脚本和机器输出不会被打断。它与 shell 补全设置菜单互相独立；两者都未配置时，App 菜单先出现。

公开 Release 的 DMG 按 Apple Silicon（arm64）和 Intel（x64）分别构建。当前 CI 使用 ad-hoc 签名，未进行 Apple 公证；macOS 首次打开可能要求用户到「系统设置 → 隐私与安全性」允许，或在 Finder 中按住 Control 点击 App 并选择「打开」。

源码开发者也可以在 macOS 本机执行：

```bash
just desktop-install
```

这会构建 `KedaCode.app` 并复制到 `~/Applications`。构建需要 macOS 12+、Rust（rustup）、  
Xcode Command Line Tools 和 pnpm。本机源码构建不签名、不公证，也不用于公开分发。

双击 `~/Applications/KedaCode.app` 后，菜单栏出现 KedaCode 图标。点击图标展开状态面板；  
点击「固定悬浮」切换成带原生标题栏的置顶窗口；「取消固定」返回图标面板。popover 失焦后  
自动收起，窗口关闭按钮只会隐藏到菜单栏。右键菜单栏图标并选择「退出 KedaCode」才会退出  
App 并回收它启动的 `kc console`。

菜单栏面板与固定悬浮窗可显示在不同桌面及其他应用的全屏空间中；在全屏浏览器里点击  
KedaCode 菜单栏图标，也应在当前空间展开面板。  
多显示器定位使用 macOS 原生逻辑坐标，在当前鼠标所在屏幕的菜单栏下方展开，  
兼容不同缩放比例以及位于主屏上方、左侧的显示器。  
macOS 13 及以上还启用 `canJoinAllApplications`，允许浮动面板加入其他应用的全屏空间  
（[Apple 窗口行为说明](https://developer.apple.com/documentation/appkit/nswindow/collectionbehavior-swift.struct/canjoinallapplications)）。

App 查找 `kc` 的位置依次包括 `~/.local/bin/kc`、`/opt/homebrew/bin/kc`、
`/usr/local/bin/kc` 和进程 `PATH`。Finder 启动时不会继承登录 shell 的 PATH；找到 `kc` 后，App
会在限时子进程中读取用户登录 shell 配置后的 PATH，并传给 Console 与后台 runner。这样通过 fnm、
`~/.kimi-code/bin`、`~/.qoder-cn/entry` 等用户目录安装的 agent CLI 也能被按 PATH 的启动门禁找到。
若 shell 初始化未在 5 秒内完成，App 会沿用自己的 PATH；对应情况会记入
`~/Library/Logs/KedaCode/desktop-console.log`。读取时 shell 的标准输入关闭，输出丢弃，只采集 PATH，
不会把 shell 中的其它环境变量复制给 Console。

### 数据与行为（两平台一致）

完整控制台在桌面宽度下固定左侧导航，长列表只滚动右侧内容；较矮窗口中的菜单可独立滚动，
主题和收起按钮仍可见。窄屏继续使用顶部导航布局。

任务卡片首行并列显示状态与最近记录的流水线节点（实现、修复、收尾、校验、审核、监督），标题下方解释该环节；
节点来自最近一次实际 Agent 调用的阶段映射，不显示粗粒度生命周期状态或六节点之外的阶段。说明不暗示该环节此刻仍在执行。
待执行任务只说明「等待 Runner 认领，本轮尚未开始」；不显示旧阶段、结果、执行器或耗时，历史信息统一在完整控制台详情的历史记录中查看。
调用记录缺失或无法映射时省略阶段徽章；活动任务用一行说明缺失，已关闭和已完成任务省略缺失说明。
PRD 归档不自动代表正在校验；只有最近一次 Agent 调用进入 verifier 阶段时才显示「校验」。
因此阶段说明解释处理环节，不一定就是失败原因；阻塞和失败卡片另显示当前状态来源，监控告警单独展示，  
不会冒充任务状态或失败原因。阻塞任务有可用摘要时，卡片与详情优先显示最近的阻塞型 PR 后监督摘要；否则显示远端最近一次 Runner 失败摘要。
网页看板列表与详情沿用相同的阶段说明。
网页看板在 PR 链接旁标记「草稿」。确认 PR 已转为 Ready 且 Issue 标签不一致时，网页详情和小窗告警会说明当前标签。

面板顶部按状态给出活动任务计数（运行 / 等待 / 阻塞 / 失败 / 状态未知），只显示不为 0 的桶，
避免溢出任务要滚到底才数得清。面板紧凑呈现前 4 项活动任务，其余可在窗口内滚动。横条表示「改动树触达」，即这次运行碰到  
PRD 影响计划中的节点，**触碰不等于改对**。不可读、不可比或没有基准时会说明原因，不画空条、  
不写 `0%`。App 不打开 GitHub、不读日志文件、不计算改动树，也不新增业务存储。

“阻塞”只对应当前监控快照的 `agent/blocked` 标签；`agent/failed` 单独显示为“失败”。历史运行失败本身  
不代表 Issue 目前仍然失败或阻塞。Issue 离开监控队列后，若缺少当前状态，历史失败归入看板的  
“未知”并保留上次运行结果，仍进入小窗活动列表以便核实。快照明确记录已关闭时，关闭状态优先于残留标签。
`agent/automated-review-passed` 归入等待；以上状态随后台监控同步更新。任务状态来源显示当前 Issue 标签或  
关闭状态；`event_label_mismatch`、`dirty_worktree_mismatch` 等监控告警独立显示，不作为状态判定依据。

监控标签仍标记运行但最近运行已结束、且没有更新的未收口运行窗口时，状态降为未知，
卡片直接提示核实。历史耗时保持账本值，不累加到现在；新轮次按 started / claimed 会话事件
取得新窗口，避免复用 Issue 首次开始日期或拼接旧结果；终态后的 Token 观测不代表重启执行。
运行标签和未收口账本不等于执行进程探活；历史关闭任务缺少关闭原因时明确披露，不推测 PR 已合并。

### 启动与前台行为

双击 `KedaCode.app` 启动时，App 会像普通 macOS 应用一样**直接打开完整控制台窗口并置于前台**：  
窗口带原生标题栏（「KedaCode 控制台」）、居中 1280×860，同时出现在 Dock 与 Cmd+Tab 中。  
关掉这个窗口后 App 退回菜单栏形态（Dock 图标消失，只在菜单栏留图标）；再点 Dock 图标、  
Cmd+Tab 回来或再次双击 `KedaCode.app`，都会把同一个控制台窗口重新拉到前台，不会另起进程。  
登录自启（autostart）传 `--autostart` 启动参数，此时只驻留菜单栏，不弹窗口。

### 托盘菜单、快捷键与系统集成

左键点击菜单栏图标展开或收起面板；右键菜单提供「打开完整控制台」「在 Dock 中显示图标」  
「登录时启动」「退出 KedaCode」。

- **打开完整控制台**：复用面板同一个 Console 地址另开一个普通窗口，直接进入 /app/dashboard；  
  面板标题栏的「控制台」按钮做同一件事。关掉这个窗口只关窗口，Console 与面板继续运行。
- **查看证据**：人审清单里的同目录图片、Markdown、日志和其他受支持的附件链接会在系统浏览器打开。
  仓库中的其他相对路径仅显示链接文字。控制台如果打开了失效地址，可点「返回控制台看板」，
  或从菜单栏重新选择「打开完整控制台」。
- **全局快捷键** Command+Shift+K：在任意前台 App 里开关面板。若该组合已被系统或其它 App 占用，  
  注册失败会写进 ~/Library/Logs/KedaCode/desktop-console.log，其余功能不受影响。
- **在 Dock 中显示图标**：默认不显示（Accessory 菜单栏模式，不占 Dock 也不进 Cmd+Tab）；  
  勾选后切到 Regular。这个开关只在本次运行内有效，重启后回到菜单栏模式。
- **登录时启动**：由 autostart 插件写入登录项，勾选状态会被持久化，下次启动按实际状态回显。
- **单实例**：重复打开 App 只会唤出已有面板，不会再拉起第二个 kc console。
- **系统通知**：任务进入需要你处理的时刻时发一条通知，标题为 `仓库名#编号 状态词`，正文为 Issue 标题：  
  - `待你审阅`：Draft PR 进入等待人工审阅；  
  - `已关闭`：Issue 已关闭（通常是 PR 合并后自动关闭，也可能是手动关闭，面板数据不区分两者，所以不写“已合并”）；  
  - `已阻塞` / `已失败`：任务阻塞或失败。  

  同一任务的同一类提醒，在任务重新开始运行之前只发一次（例如“待审阅”与“等待 CI 复查”来回切换不会重复弹出）；  
  首轮读数只建立基线，不补发打开 App 前就已存在的状态。通知不含代码、日志、PR 正文或阻塞摘要。  
  首次通知前 macOS 会请求通知权限；未授权时通知静默丢弃，面板显示不受影响。

#### 源码开发时的 Console 更新提醒

可编辑安装下，打开看板时会比对本地 Git 提交、前端构建和 Console 启动提交。出现差异时，点击 **立即更新** 即可应用当前工作树。前端过期时会运行 `just console-sync`，需要本机能找到 just、pnpm 和已安装的前端依赖。构建失败可在横幅重试。

后端也过期时，macOS 和 Linux 的 `kc console` 会在原端口重启当前实例，页面确认新提交后自动刷新。Windows 或由其他服务器托管时按提示手动重启。更新不会拉取 Git、重装 CLI 或重启 daemon。未提交的改动不触发提示。

源码开发时，macOS 可用 `just refresh-kc restart` 调用 `just desktop-install` 重建并安装桌面 App（含前端同步），将全局 CLI 以 editable 方式绑定到当前工作树，再重启运行中的 Console。执行前先等使用全局 CLI 的任务结束并停止相关 daemon，安装后再启动 daemon。
首次从普通安装执行此命令也会切换为 editable。绑定期间请保留该工作树。只同步前端与 CLI 可运行 `just refresh-kc`。
独立启动的 Console 会尝试重用原端口。若启动失败，脚本会打印启动日志的路径。

## 系统托盘 App（Windows）

Windows 与 macOS 共用同一个 Tauri 工程和同一份 `kc console`。App 常驻系统托盘：左键点击  
图标展开/收起状态面板，右键菜单提供「打开完整控制台」「登录时启动」「退出 KedaCode」。  
面板与悬浮窗的读法、阶段说明、刷新节奏与 macOS 完全一致，见上面的「数据与行为（两平台一致）」。  

### 构建与安装

公开 Release 按 x64 构建 NSIS 安装包 `kedacode-desktop-windows-x64-setup.exe`，与同版本的  
Python 包、macOS DMG 一起校验 `SHA256SUMS`。安装方式二选一：  

```powershell
kc desktop install
```

命令需要新版 GitHub CLI（`gh`）。它下载与当前 CLI 版本匹配的安装包，校验 SHA-256 和 Sigstore 来源证明，确认来自 `ZataZhang/keda` 的发布工作流和对应版本标签，再静默安装到 `%LOCALAPPDATA%\KedaCode`。安装无需管理员权限，后续运行同一命令可就地升级。

自动安装优先通过 `gh release download` 获取同一版本的 Windows 安装包、`SHA256SUMS` 和 Sigstore bundle。下载失败时会尝试使用 Windows 自带的 `curl.exe` 访问公开 Release。无论走哪条下载路径，均会在运行安装包前检查 SHA256 和发布来源。

也可以从 GitHub Release 下载安装包，并在运行前 [用 GitHub CLI 验证来源](https://cli.github.com/manual/gh_attestation_verify)。同时下载对应的 `.sigstore.json`，以 `--bundle` 指定该文件，并传入 `--repo ZataZhang/keda`、`--signer-workflow ZataZhang/keda/.github/workflows/release.yml` 和对应标签的 `--source-ref refs/tags/vX.Y.Z`。安装后从开始菜单启动 KedaCode，托盘会显示图标。

Windows 构建使用 Tauri 默认的 per-user 安装模式，安装时若缺少 WebView2 运行时，安装程序会  
按 Tauri 默认策略下载引导程序。安装包当前未做代码签名，首次运行时 SmartScreen 可能提示  
「未知发布者」，需要选择「更多信息 → 仍要运行」。  

源码开发者也可以在 Windows 本机执行：  

```bash
just desktop-install
```

这会构建 NSIS 安装包并启动交互式安装。构建需要 Rust（rustup + MSVC 工具链）、  
Visual Studio 生成工具（C++ 桌面开发）、pnpm 与 WebView2；`pnpm --dir desktop build`  
会按 `tauri.windows.conf.json` 只产出 NSIS 安装包。  

### 启动与前台行为

双击开始菜单中的 KedaCode 会启动 `kc console` 并打开完整控制台窗口（1280×860 居中，  
带原生标题栏、在任务栏占位）；登录自启（`--autostart`）只驻留托盘，不弹窗口。  
面板失焦后自动收起，关闭按钮只把面板隐藏到托盘；右键「退出 KedaCode」才会退出 App  
并回收它拉起的 `kc console`（连同 uv 启动器下面的 Python 子进程）。  

与 macOS 的行为差异：  

- 没有 Dock 概念，右键菜单不提供「在 Dock 中显示图标」；  
- 面板定位到托盘图标上方居中（macOS 是菜单栏下方），多显示器时跟随托盘所在屏幕；  
- 面板与悬浮窗不在任务栏占位，完整控制台窗口是唯一的任务栏入口；  
- 日志写到 `%LOCALAPPDATA%\KedaCode\logs\desktop-console.log`；  
- 启动 Console 时以无控制台窗口方式运行，不会闪出黑色控制台窗口。  

App 查找 `kc` 的顺序是 `%USERPROFILE%\.local\bin\kc.exe`（`uv tool install` 的默认位置）、  
`%APPDATA%\Python\Scripts\kc.exe`（`pip --user`），最后回落到进程 `PATH`；找到后把  
Console 与后台 runner 的 PATH 原样传下去，因此经用户目录安装的 agent CLI 也能被启动门禁找到。  

### 托盘菜单、快捷键与系统集成

- **打开完整控制台**：复用面板同一个 Console 地址另开普通窗口，直接进入 /app/dashboard；  
  面板标题栏的「控制台」按钮做同一件事。关掉这个窗口只关窗口，Console 与面板继续运行。  
- **全局快捷键** Ctrl+Shift+K：在任意前台程序里开关面板；被占用时注册失败写进日志，  
  其余功能不受影响。  
- **登录时启动**：由 autostart 插件写入当前用户的启动项，勾选状态会被持久化，下次启动按  
  实际状态回显。  
- **系统通知**：与 macOS 相同——任务进入「待你审阅」「已关闭」「已阻塞」「已失败」时各发一条通知，  
  同一任务同一类提醒在重新运行前只发一次，首轮读数只建立基线。未授权时通知静默丢弃，面板显示不受影响。  
- **单实例**：重复打开 App 只会唤出已有面板/控制台，不会再拉起第二个 `kc console`。  

## 独立桌面窗口

网页看板上的「开启独立窗口」使用默认依赖 `pywebview`，临时打开一个紧凑窗口，不创建菜单栏  
图标。源码环境执行 `uv sync` 即可同步默认依赖；只检查是否安装可运行：

```bash
uv run python -c "import importlib.util; print(importlib.util.find_spec('webview') is not None)"
```

升级运行时：`uv sync --upgrade-package pywebview`。这条路径在 macOS、Windows、Linux 上打开  
独立窗口；macOS 菜单栏交互请使用上面的 `KedaCode.app`。

## 前置条件

- 本机正在运行 `kc console`，且监听回环地址（`127.0.0.1` / `localhost` / `::1`）。  
  绑定到非回环地址时，开启窗口的请求会被直接拒绝。
- 独立窗口路径使用 KedaCode 默认依赖 `pywebview`。若当前环境缺失该依赖，网页看板照常可用，  
  页面上的按钮旁会提示如何恢复默认依赖。
- 平台支持系统窗口：macOS / Windows / Linux。其余平台状态为  
  「当前操作系统不支持系统窗口」。

`pywebview` 在不同平台拉起的原生后端不同（macOS 走 PyObjC/Cocoa，Windows 走  
WebView2 或 WinForms，Linux 走 GTK/WebKit）。这类依赖是**运行时按 `import` 探测**的，  
所以「Python 包能导入」不等于「已经做成可双击的桌面 App」——真正的打包发行  
（macOS 用 py2app、Windows/Linux 用 PyInstaller）不在本次范围内，仍按 `kc console`  
的源码运行方式使用。

## 使用独立窗口

1. 打开 `http://127.0.0.1:<port>/app/dashboard/`，在「值守看板」视图里。
2. 点「开启独立窗口」。第一次会新建窗口；再次点击**只把已有窗口带到前台**，  
   不会开出第二个窗口。
3. 点窗口内的「关闭」请求关窗。后端只发一个关闭工单，由窗口自己退出，  
   **不做进程强杀**，因此不会留下半个窗口。

窗口与看板用**同一个刷新节奏**（15 秒一轮任务摘要）；触达读数每轮最多读取窗口里  
前 4 项，滚动到的行写明「本轮未取数」，不会为剩下的行追加取数。

## Console origin 从哪里来

窗口固定加载 `{console_origin}/app/companion/`，这个 origin **不是**前端或请求体给的：

- 后端取 ASGI `scope["server"]`，即 uvicorn 实际绑定的 host/port。这个值不来自  
  `Host` 头，所以伪造 `Host` 改变不了判定结果。
- 状态变更类的 POST 还要求请求头的 `Origin` 与该绑定同源：scheme 必须是 `http`、  
  主机必须是回环别名（`127.0.0.1` / `localhost` / `[::1]` 指向同一个本机 Console，  
  都算同源）、端口必须等于实际端口、且不带 path / query / fragment。
- 不一致或缺失 → `403`，并且**不会**启动任何进程。
- 校验通过后，**窗口地址由绑定地址推出**（IPv6 字面量会补上方括号），不回显  
  请求头里的 host：`localhost` 与 `127.0.0.1` 都能开窗口，但 helper 的启动参数与  
  WebView 加载的 URL 一律写后端自己绑定的那个 origin。

`GET .../desktop-companion/status` 是只读探针，不要求 `Origin`（浏览器对同源 GET  
可能根本不发这个头，原生窗口里的轮询也是普通 HTTP 客户端）。

## 排查

| 现象                   | 先查什么                                                                                         |
| -------------------- | -------------------------------------------------------------------------------------------- |
| 按钮旁提示桌面运行时缺失         | `uv run python -c "import webview"`；源码环境执行 `uv sync` 后重启 Console                             |
| 写「当前操作系统不支持系统窗口」     | 该平台没有可置顶窗口的常规路径，用网页看板                                                                        |
| 点了没出现窗口，状态是 `failed` | 看 `detail` 里的退出码；无 GUI 会话（SSH、cron、`launchd` 后台）是最常见原因                                       |
| Console 重启后旧窗口还留着    | 新 Console 按 `console_session` 认不出前任的窗口，因此状态回到「未开启」；再点一次会开一个新窗口，旧窗口按会话身份判定前任 Console 已不在，自行退出 |
| 窗口显示「读不到 Console」    | Console 停止或端口变了。恢复后窗口自己重新加载；期间看板仍可直接用                                                        |
| 同一入口反复点击开出多个窗口       | 不应发生：已存在本入口的窗口时只递增聚焦工单。看到两个窗口通常意味着**有两个 Console 进程**，每个入口各管自己的窗口，互不接管                        |

辅助文件与判据：pidfile 名为 `desktop-companion.pid`，三行分别是 helper 的 pid、  
命令行标记 `-m backend.engines.desktop_companion.helper`、写入它的 Console 会话身份。  
命令行标记避免 pid 复用把别的进程误认成窗口，会话身份避免另一个 Console 进程把  
别人的窗口报成「已聚焦」或替对方关窗。

## 触达读数为什么是「弱信号」

窗口里的 `touched/judgeable` 来自现有  
`GET /api/v1/agent-runner/backlog/prds/{encoded_path}/progress` 契约，  
看板与小窗共用同一个来源，没有第二套检测逻辑。以下情况一律**不画条**并写明原因：

- `no prd`：该 Issue 没关联 PRD，没有可比对象；
- `no worktree` / `no_tree`：找不到执行工作区或没有影响树；
- `no_nodes`：已读取 PRD，但影响树中没有标记为新增、修改或删除的文件或目录，无法计算触达比例。影响树支持 Markdown 小节标题和独立的粗体树名。
- `no base`：没有有效 merge-base，此时显示 `-`，而不是 `~0/y`；
- `terminal_archive`：已归档终态，不参与分支比较；
- `ambiguous`：多个工作区候选，无法确定比较对象；
- `unavailable`：查询或 git 命令失败。

Issue 与生命周期账本可能仍保存 PRD 创建时的 `tasks/pending/` 路径。主仓库 pending 文件缺失时，
进度读取先查主仓库 archive；若主仓库尚无副本，再按文件名查找唯一匹配的执行工作区，并优先读取
工作区 archive、再读 pending。只有主仓库与匹配工作区都找不到文件时才报告 PRD 不存在。
`terminal_archive` 只表示 PRD 已归档到主仓库；工作区中的归档副本仍按执行分支计算触达读数。任务详情会显示归档所在位置及实际 PRD 路径。

`judgeable = 0` 属于「无法判定」，同样不画条、不写 `0%`；`unresolvable` 节点以  
`?n` 单独披露，不进分母。
