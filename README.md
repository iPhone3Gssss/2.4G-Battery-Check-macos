# 2.4G Battery Check（Swift / AppKit + IOKit 原生重写版）

macOS 菜单栏小工具：读取 2.4G 无线键鼠接收器（及蓝牙 / USB 设备）的电量并在菜单栏、下拉面板与主窗口中展示。
当前版本是原 2.4G Battery Check（Python + PySide6 + ctypes）的**原生 Swift 重写版**：界面全部用 AppKit 手写绘制，HID 访问直接用 IOKit，玻璃质感使用 macOS 26 的 `NSGlassEffectView`（Liquid Glass）；蓝牙外设电量通过公开的 CoreBluetooth GATT Battery Service（0x180F / 0x2A19）读取。协议解析、设备筛选、电量换算、提示文案与交互逻辑均与原 Python 版本保持一致。

## 系统要求

- macOS 26.0 及以上（`NSGlassEffectView` 需要 macOS 26 SDK）
- Xcode 26 / Swift 6 工具链（`swift-tools-version: 6.0`，语言模式 v5）
- 空工程构建即可，无第三方依赖

## 构建与运行

```bash
# 开发构建 / 运行（非 .app 包，适合调试）
swift build
swift run BatteryCheck --demo           # 演示模式：两台模拟设备，不访问真实硬件

# 单元测试（40 项）
swift test

# 打包成 .app（生成图标、Info.plist 与 ad-hoc 签名）
./scripts/build_app.sh release          # 产物：dist/2.4G Battery Check.app
ARCHS="arm64 x86_64" ./scripts/build_app.sh release   # 通用二进制（arm64 + x86_64）
./scripts/build_app.sh debug
```

> 建议以 `dist/2.4G Battery Check.app` 运行：HID 访问需要的「输入监控」授权与代码签名绑定，ad-hoc 签名在每次重新构建后都会变化，因此重建后需要在系统设置里重新勾选一次。
>
> 蓝牙电量走 CoreBluetooth：Info.plist 已包含 `NSBluetoothAlwaysUsageDescription`，首次运行时系统会弹出「想要使用蓝牙」授权框，点「允许」后自动补扫一轮即可显示，不需要「输入监控」授权。该能力要求进程经 LaunchServices / launchd 以 `.app` 身份启动（Finder 双击、`open`、开机自启均满足）；从终端直接执行包内可执行文件时父进程是 shell/宿主应用，TCC 会把隐私责任归给父进程导致进程被中止，因此程序会主动跳过蓝牙读取并给出提示（`--diag` 同理，需要诊断蓝牙设备请用 `open "dist/2.4G Battery Check.app" --args --diag` 后查看 `~/Library/Logs/2.4GBatteryCheck/diagnostics.txt`）。

## 预编译版本

- GitHub Releases 提供最新构建的压缩包 `2.4G-Battery-Check-v1.0.20-macOS-universal.zip`（arm64 + x86_64 通用二进制，ad-hoc 签名，macOS 26.0+）以及源码包 `2.4G-Battery-Check-v1.0.20-source.zip`，下载解压后把 `.app` 拖进「应用程序」即可。首次运行若被 Gatekeeper 拦截，请右键打开或在「系统设置 › 隐私与安全性」里允许。
- 仓库只保留最新版源码，不存放编译产物；`.github/workflows/publish.yml` 会在 macOS runner 上执行 `swift test`、构建通用二进制 `.app`、打包源码，并重建 Release（清除旧版本，只保留最新一个版本及两个附件）。在 Actions 页面手动运行 “Publish release” 可重新发布。

## 启动参数

| 参数 | 作用 |
| --- | --- |
| （无） | 正常启动：显示主窗口、开始扫描；同一时间只允许一个实例 |
| `--tray` | 静默启动：不显示主窗口，只驻留菜单栏图标（开机自启使用） |
| `--demo` | 演示模式：不访问硬件、不读写自启配置，载入两台模拟设备展示界面 |
| `--diag` | 只打印并写入诊断报告（`~/Library/Logs/2.4GBatteryCheck/diagnostics.txt`），不启动界面 |
| `--debug` | 输出 DEBUG 级别日志 |

## 功能

- **菜单栏图标**：单个模板电池图标，显示所有设备中最低的一档电量；休眠时沿用最后一次有效读数，充电中显示闪电；没有任何读数时显示半透明空电池。悬停提示列出每台设备的状态。
- **电量面板**：左键点击菜单栏图标，在图标正下方展开 Regular 磨砂玻璃面板（叠加主题染色，浅色主题在浅色或深色桌面下都保持浅底高对比文字与深色电量数字），列出每台设备的名称、连接方式/状态、电量数字与电池符号；底部有「立即刷新」与「显示主界面」。打开面板直接展示扫描线程的最新结果，不会因点击图标额外触发设备读取（需要立刻重读时按「立即刷新」）。失去焦点自动收起。
- **主窗口**：不透明窗口 + Regular 玻璃卡片（240×224），每张卡片含设备插画（键盘/鼠标/耳机/其他）、名称、`键 · 产品名`、连接状态、电量百分比与电池符号；只列出有电量读数的设备。只有一台设备时卡片水平居中，多台时从左到右排列。右键卡片可「重命名设备…」「复制设备信息」「恢复默认名称」，左键点击复制设备信息；原地重命名的输入框文字在框内垂直居中。
- **电量稳定显示**：由电压换算电量的设备（如 VGN 鼠标约 4mV 对应 1%）读数会随负载抖动，扫描器对百分比做按时间衰减的指数平滑并要求新值持续一段时间（差 2% 以上保持 15 秒、1% 缓慢漂移保持 60 秒）才更新显示，连点菜单栏图标或短暂移动鼠标不会让数字来回跳。
- **设置面板**：刷新间隔（15 秒 / 30 秒 / 1 分钟 / 5 分钟）、立即刷新、低电量提醒开关与阈值（10% / 20% / 30%）、隐藏设备未上报电量开关（开启后主窗口、下拉面板、菜单栏提示与设备统计里都不再出现状态为「设备未上报电量」的设备）、开机自启、主题（白天 / 夜间 / 跟随系统）、退出程序。
- **低电量通知**：屏幕右上角堆叠式极简液态玻璃卡片（`NSGlassEffectView` Regular 玻璃 + 极薄高光反光，无实色底、无图标底板），5.2 秒自动消失；左侧仅一枚语义色电量符号（低于阈值告急红 / 低电量提醒偏低橙 / 信息提示蓝，通知不使用绿色），右侧为标题与最多两行正文（超出自动截断）。深色主题用白色 / 浅灰文字，浅色主题用深灰文字，两种外观下都保持足够对比度与可读性。静默启动首轮不弹；同一次低电量只提醒一次；打开面板或主窗口前自动收掉。
- **蓝牙设备电量**：蓝牙 HID 设备（BLE / 经典蓝牙）在界面中以「蓝牙」标注，电量通过 CoreBluetooth 的 GATT Battery Service（0x180F）读取 Battery Level 特征（0x2A19）。只查询系统当前已连接且声明了电池服务的蓝牙外设，按 `PhysicalDeviceUniqueID`（即 `CBPeripheral.identifier`）精确匹配；读完立即取消本进程的 GATT 连接，不影响系统原有的蓝牙连接。蓝牙 GATT 电量（0x2A19）本身就是设备上报的百分比，直接采用原始读数、不套用电压平滑器，因此与「系统设置 › 蓝牙」显示的电量保持一致。读数缓存 12 秒，避免扫描器的快速重试反复建立连接；设备未提供电池服务时显示「设备未上报电量」，蓝牙关闭 / 未授权时显示「不支持」并在诊断报告里说明原因。
- **输入监控授权**：启动时检查 `IOHIDCheckAccess`，未授权时申请一次并每 2 秒轮询；拿到授权后自动补扫一轮并重启一次让权限生效；界面和通知里提供「去授权」入口，直接打开系统设置对应面板。蓝牙电量读取不依赖该授权。
- **开机自启**：写入 `~/Library/LaunchAgents/com.vgn.2gbatterychk.plist`（参数为当前可执行文件 + `--tray`）；程序挪动位置后 `Autostart.syncPath()` 会自动改写并重新装载。
- **主题**：白天 / 夜间 / 跟随系统；跟随系统时每 5 秒检查一次系统深浅色并热切换（窗口、卡片、面板、通知、菜单栏图标一起变）。
- **诊断报告**：`--diag` 输出候选设备、各接口报告长度、协议匹配结果与失败原因（蓝牙设备额外输出蓝牙设备标识），格式与上游一致，方便反馈问题。

## 支持的协议

`Protocols.swift` 中按以下顺序尝试（厂商特征最强的在前，标准 HID 电池兜底）：

1. 蓝牙 GATT 电池服务（CoreBluetooth 0x180F / 0x2A19，仅匹配 Transport 为蓝牙的设备）
2. 贝盈 Beiying
3. 逸动 Evision
4. 瑞昱 RyFeature（feature 报表）
5. Nordic 52
6. Nordic 54
7. Keychron
8. Logitech HID++ 1.0（寄存器读取电量与设备名）
9. Realtek 推送
10. 通用 HID Battery（`BATTERY_USAGES` 标准电量页）

设备筛选、休眠退避（唤醒突发窗口 / 休眠拉长间隔 / 无数据降级）与多接口合并去重逻辑与上游 `scanner.py`、`protocols.py` 一一对应。

## 数据与文件位置

| 项目 | 路径 |
| --- | --- |
| 日志 | `~/Library/Logs/2.4GBatteryCheck/app.log` |
| 诊断报告 | `~/Library/Logs/2.4GBatteryCheck/diagnostics.txt` |
| 开机自启 | `~/Library/LaunchAgents/com.vgn.2gbatterychk.plist` |
| 单实例锁 | `~/Library/Application Support/2.4GBatteryCheck/instance.lock` |
| 设置 | `UserDefaults` 域 `com.vgn.2gbatterychk`（键名与上游一致：`refresh_seconds`、`theme`、`autostart`、`low_battery_alert`、`low_battery_threshold`、`custom_names`；新增 `hide_unreported` 控制隐藏未上报电量的设备） |

> 设置保存在本应用自己的 `UserDefaults` 域里，与上游 Python 版的 `QSettings`（`com.vgn-battery.2.4G Battery Check.plist`）互不影响，两个版本可以同时安装。

## 目录结构

```
2.4G-Battery-Check/
├── .github/workflows/publish.yml      # CI：测试、构建通用 .app 并重建 Release
├── Package.swift
├── Resources/app.png                  # 应用图标源图
├── scripts/build_app.sh               # 打包 .app（读 AppInfo.version 生成 Info.plist，可用 ARCHS 指定架构）
├── Sources/
│   ├── BatteryCheck/main.swift        # 入口：参数解析、单实例、NSApplication 装配
│   └── BatteryCheckKit/
│       ├── AppInfo.swift              # 版本、标题、bundle id、日志/支持目录
│       ├── Log.swift                  # 文件 + stdout 日志
│       ├── Settings.swift             # UserDefaults 设置
│       ├── Theme.swift                # 深浅主题色板与电池电量配色
│       ├── SingleInstance.swift       # 单实例锁与已运行提示
│       ├── Autostart.swift            # LaunchAgent 自启
│       ├── Access.swift               # 输入监控授权 / 打开隐私面板 / 重启
│       ├── Models.swift               # 设备、读数、协议抽象
│       ├── HIDReportDescriptor.swift  # HID 报告描述符解析（接口分类用）
│       ├── HIDCore.swift              # IOKit 枚举、打开、feature/interrupt 收发
│       ├── Protocols.swift            # 各厂商电量协议（含蓝牙 GATT 协议）
│       ├── BluetoothBattery.swift     # CoreBluetooth 蓝牙电量读取（0x180F/0x2A19）
│       ├── Scanner.swift              # 后台扫描、退避调度、结果广播
│       ├── Diagnostics.swift          # --diag 报告
│       └── UI/
│           ├── AppController.swift        # 总控：扫描接线、面板/窗口/通知/授权轮询/主题同步
│           ├── StatusBarController.swift  # 菜单栏图标与右键菜单
│           ├── TrayPopupController.swift  # Regular 玻璃电量面板
│           ├── MainWindowController.swift # 主窗口、卡片网格、底部状态
│           ├── DeviceCardView.swift       # 设备卡片与原地重命名
│           ├── SettingsPanelView.swift    # 设置面板
│           ├── ToastManager.swift         # 低电量通知
│           ├── Controls.swift             # 自绘分段控件与胶囊/链接按钮
│           ├── GlassSupport.swift         # NSGlassEffectView 封装、染色与边缘反光
│           ├── BatteryGlyph.swift         # 模板电池图标（菜单栏/卡片/面板/通知共用）
│           ├── DeviceArt.swift            # 键盘/鼠标/耳机/通用设备插画
│           └── Fonts.swift                # 字体与文字绘制辅助
└── Tests/BatteryCheckKitTests/BatteryCheckKitTests.swift
```

## 与上游的关系

- 协议实现、设备筛选、电量曲线、休眠调度、UI 文案与布局尺寸均移植自原 Python 版本，不参与本工程构建。
- 未移植上游的 Qt 相关依赖与 `QSettings` 存储位置；多语言、自动更新等上游没有的功能也未添加。
- 原项目版权归其作者所有；本重写版仅作原生实现参考。
