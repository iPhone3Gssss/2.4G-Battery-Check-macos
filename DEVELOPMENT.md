# 2.4G Battery Check — macOS 原生移植版

常驻托盘的 2.4G 外设电量监控。直接和 USB 接收器的 HID 私有协议通信读取**真实电量**，
不装厂商驱动、不猜数值。

本目录是 [InkRain/2.4G-Battery-Check](https://github.com/InkRain/2.4G-Battery-Check)
（Windows / PySide6 + ctypes 调 `setupapi.dll` / `hid.dll`）的 macOS 移植。HID 后端整体
换成 macOS 原生 IOKit（`IOHIDManager` / `IOHIDDevice`），**不依赖 hidapi、pyobjc 等
第三方库** —— 只有一个依赖：PySide6。

协议逆向与最初的实现都来自原作者 [InkRain](https://github.com/InkRain)，在此致谢。

## 实机结果（macOS 26，本机复测）

| 设备 | 协议 | 结果 |
|---|---|---|
| `3554:FB3E` VGN DragonFly F2 Pro Max | Compx/Nordic 52 | **20%**（未充电，3601 mV） |
| `046D:C53F` 罗技 G304（Lightspeed 接收器） | Logitech HID++ 2.0 | **90%**（AA 电池，不充电） |
| `25A7:FA70` 新盟 XM-RF87 2.4G 接收器 | — | **未上报**（固件不回报电量，见下） |

鼠标读数连续多次复现一致；接收器回包延迟约 0.02 s，刷新间隔按 15 秒~5 分钟可调。

## 1.0.15 改动：全量复核后的等价精简

对 v1.0.14 全量复核（AST 零引用/重复定义扫描、类属性与 ctypes 绑定核对、
pyflakes、compileall），复核两遍 2.4G 协议层后，只做**等价**精简，不改读数路径：

| 精简项 | 位置 | 依据 |
|---|---|---|
| `kIOHIDReportTypeInput` | `app/hid/core.py` | 全仓 0 引用 |
| `IOHIDElementGetReportID` / `IOHIDElementGetReportSize` 两条 ctypes 声明 | 同上 | 声明后从未调用 |
| `KeychronProtocol.USAGE_PAGE` / `USAGE`（值为 0 的占位） | `app/engine/protocols.py` | 类内从未读取，matches 只认 VID/PID |
| `_parse()` 恒为 `"2.4G"` 的 `conn` 返回值 | 同上 | 改成二元组，调用方直接写 `"2.4G"` |
| Realtek 推送通道判据在 `matches`/`query` 各写一遍 | 同上 | 收成 `_collections()` 共用，避免两处筛法漂移 |
| Keychron `colls = [i for i in device.vendor_collections]` | 同上 | 多余的列表拷贝 |
| `STYLE_FROSTED` / `STYLE_CLEAR` / `_GLASS_REGULAR` 与 `Backdrop.style` | `app/core/vibrancy.py` + 3 个 UI 文件 | 3 处构造全传 `STYLE_CLEAR`，磨砂分支永不触发；改为固定 Clear，`clear` 属性按 `kind == "glass"` 判断 |
| spec 里 `_read_version()` 的兜底值 `"1.0.13"` | `2.4G-Battery-Check.spec` | 与当前版本不一致，同步为 1.0.15 |

**协议层复核两遍结论**：`BATTERY_USAGES` 四族标准 HID 电量用法、logicalMin/Max 折算、
Feature 元素豁免时间戳、严格 `vendor_collections` 筛选、`Protocol.passive` 与陌生品牌
只读优先排序、9 个协议的注册表顺序，全部保持不变；本轮没有任何协议匹配/读数逻辑改动。

**孤儿代码**：扫描剩余的「0 引用」项均为合理项 —— `__enter__`/`__exit__` 供
`tools/probe_*` 的 `with HidDevice(...)` 使用，`set_window_level` 与两个层级常量供
`tools/shot_macos.py` 实拍使用，其余是 Qt 事件钩子；不存在无调用方的残留。

**验证**：6 套自测 + cocoa 平台界面自测（63 条断言）全过；`pyflakes` 0 告警、
`compileall` 通过；包内符号反查（模块 171）确认新符号在包内、删掉的符号已消失；
打包版实机：主界面右下角 `v1.0.15`、面板「立即刷新」保持显示「正在刷新…」、
「显示主界面」日志有 `打开主界面`、三台设备仍被正确识别；签名与版本校验通过。

## 1.0.14 改动：面板两个按钮真正能用 + 插画对应关系固化

### 1）「显示主界面」点了没反应：缺一次应用激活

面板是 `Qt::Popup` 窗口，应用又是 `LSUIElement`（无 Dock 图标的 accessory）。
从别的程序里点菜单栏图标弹出面板时，**应用不是前台**，macOS 会把落在非前台
窗口上的第一次点击当成「激活这个应用」吃掉 —— 用户看到的就是点按钮没反应。

修法在 `TrayPopup.show_panel()`：显示后显式 `makeKeyAndOrderFront:` +
`activateIgnoringOtherApps:` 把应用真正激活一次（系统自己的菜单/popover 弹出
即成为前台，也是同一套做法）。

确定性复现：让 Finder 保持前台、本应用切 accessory 后弹面板，用 CoreGraphics
发真实鼠标事件点「显示主界面」—— 修复前第一次点击没有任何事件到达控件，
修复后第一次点击即收到 `MouseButtonPress/Release` 并触发信号。

### 2）「立即刷新」也像坏了：Qt 把面板收走了

诊断里两个按钮的信号其实都触发了、`set_refreshing()` 也把标题行写成了
「正在刷新…」，但 `Qt::Popup` 会在**任何一次**鼠标点击后自动收起窗口（连点在
自己的按钮上也不例外）。反馈刚写上去面板就消失，用户自然觉得「没反应」。

修法在 `BatteryApp._manual_refresh()`：刷新前记下面板是否开着，排一轮扫描后
用 `QTimer.singleShot(0, ...)` 在 Qt 收完的那一拍把面板 `show()` 回来（不改几何、
不重挂玻璃）。于是点「立即刷新」→ 面板保持显示「正在刷新…」→ 新结果到达时
`set_states()` 把时间戳写回。主界面那个「立即刷新」不受影响：面板本来没开。

「显示主界面」仍是显式收面板再开主窗口，不受恢复逻辑影响。

> 排查时的一个坑：`python main.py --demo` 从不调用 `BatteryApp.run()`，面板的
> 三个信号根本没接线。用演示模式复现「按钮没反应」得到的全是假象，本节结论
> 全部来自完整接线 + 真实系统点击事件。

### 3）鼠标 / 键盘示例插图：复核 + 固化断言

复核了三处上下文，确认对应关系本来就是对的：

| 环节 | 结论 |
|---|---|
| `KNOWN_DEVICES` 型号表 | `320F:5088` VGN S99 = 键盘、`3554:FB3E` F2 Pro Max = 鼠标、`25A7:FA70` 新盟 = 键盘、`046D:C547` = 鼠标 |
| `_ICON_MAP` 产品图 | `icon_v108.png` 是横幅键盘照、`icon_dragonfly.png` / `photo_f2promax.png` 是竖向鼠标照，与各 key 登记的类型一一对应 |
| 卡片 / 面板行绘制 | 都由 `DeviceInfo.kind` 分派：键盘画键帽阵列、鼠标画蛋形剪影；有产品图则按横/竖选布局 |

demo 主界面实拍（VGN S99 键盘 + Logitech 鼠标）、打包版真实运行实拍
（G304 鼠标）、扫描日志（`3554:FB3E mouse` / `046D:C53F mouse` /
`25A7:FA70 keyboard`）三处都一致，没有发现配反。

为防止后续改动把图弄反，`tools/test_overlay_ui.py` 新增 35 条断言：产品图
文件存在且能加载、图片横竖方向与型号表登记的类型一致、`guess_kind` 对型号表
每一台都返回登记类型、`kind_from_name` 的鼠标/键盘关键词、四类插画都能绘制。

### 4）版本号

`APP_VERSION` 递增到 `1.0.14`（`spec` 自动读取，界面右下角与 `Info.plist` 同源）。
这样能和缺了激活修复的 1.0.13 包明确区分。

### 验证

| 项 | 结果 |
|---|---|
| 完整接线 + CGEvent 真实点击 | 刷新 → 面板保持、标题「正在刷新…」；显示主界面 → 面板收起、主窗口显示 |
| 后台失焦（Finder 前台 + accessory） | 第一次点击即触发，不再被激活吃掉 |
| 六套自测 | 全过（含新增 35 条插画/类型断言）；cocoa 平台再跑一遍全过 |
| `pyflakes app/ main.py tools/` | 0 告警 |

遗留：每次重新签名后 TCC「输入监控」会回到 denied，需手动勾选一次（macOS 机制）。

## 1.0.13 改动：菜单精简到两项、右下角版本号、修好右键改名

### 1）菜单栏右键只留「打开主窗口 / 退出」

原来七项（查看电量面板、立即刷新、输入监控授权…、重新申请授权、在 Finder 中显示、
退出…）。删掉的动作都还有更直接的入口，不是把功能删了：

| 删掉的动作 | 现在的入口 |
|---|---|
| 查看电量面板 | 左键点菜单栏图标（本来就是主入口） |
| 立即刷新 | 电量面板底部 / 主界面的「立即刷新」按钮 |
| 输入监控授权… | 主界面底栏「去授权」（未授权时才出现）、面板里的橙色提示 |
| 重新申请授权、在 Finder 中显示 | 系统设置里「−」删掉再重新勾选即可 |

顺带清掉三处随之变成孤儿的代码：`access.reset_grant()`、`access.reveal_in_finder()`、
`_BUNDLE_ID` 常量，以及 `app._repair_access()` 整个方法。`_open_privacy_settings()`
保留（主界面和面板都在用），只是提示文案里去掉了已经不存在的菜单项。

### 2）主界面右下角显示版本号

底栏那一行最右侧加 `v1.0.13`，和左侧状态文字同样的淡色小字、同一基线。

版本号只有一个来源：`app/core/paths.py` 的 `APP_VERSION`。打包时 `spec` 从该文件里
读出来写进 `Info.plist`（正则抠一行常量，不 import 模块 —— 避免 spec 进程的
`sys.path` 找不到项目根）—— 界面上写的和包里装的永远一致。

### 3）右键改名「弹一下就自己退了」：两个真实原因

复现方式：真鼠标右键卡片 → 点「重命名设备…」。原来两处都会让它秒退。

**原因一：菜单被唤起它的那一次「抬起」关掉。** 原生弹出窗在 `show()` 之后才拿到
鼠标捕获，所以右键那一按的**抬起**会落到刚出现的菜单上。旧代码只看坐标，落点正好在
内边距（y≈0）→ 判定「点在菜单外」→ 立即 `hide()`。用户看到的就是菜单闪一下。
修法同 `QMenu` 内部：记 `_pressed`，只有「在本菜单里按下过」的抬起才算点选。

**原因二：菜单收起瞬间的失焦被当成「用户点走了」。** 弹出窗一关，辅助应用把激活
状态交还系统，Qt 随即给刚建好的输入框发一次 `FocusOut`；旧代码照常提交 → 输入框
消失。修法：`_focus_edit()` 先设焦点，窗口还没成为 key window 就隔 60 ms 重试
（最多 5 次）；建立后 0.8 秒内的 `FocusOut` 一律当噪声，把焦点抢回来。

同时把「点别处就保存」补成真的：macOS 上按钮/标签都不抢焦点，光等 `FocusOut`
输入框会一直黏着 —— 改名期间挂一个全局事件过滤器，只要按下点落在输入框之外就收尾
（Finder 的原地改名就是这么做的）。回车保存、Esc 放弃不变。

### 验证

| 项 | 结果 |
|---|---|
| 真鼠标走一遍 | 右键卡片 → 菜单常驻 → 点「重命名设备…」→ 输入框出现且**停在原地**（1.5 s 后逐像素比对仍一致）→ 回车提交、点击面板收尾，两条路径都正确 |
| 菜单栏右键 | 只有「打开主窗口」+ 分隔线 +「退出」，菜单不再一闪就关 |
| 版本号 | 实拍右下角 `v1.0.13`；`spec` 读到的版本与代码一致（有断言） |
| 离线自测 | 7 套全过（`test_overlay_ui` 增到 24 条断言：失焦噪声、点外收尾、菜单按下判定、版本号位置） |
| 静态检查 | `pyflakes app/ main.py tools/` 0 告警 |

> 离屏平台（`QT_QPA_PLATFORM=offscreen`）下不要创建 `GlassMenu`/`MainWindow`：
> 它们要拿 `winId` 里的原生 NSView/NSWindow，离屏平台的 winId 不是真指针，会段错误。
> `test_overlay_ui` 里主界面那段因此只在 `cocoa` 平台跑。

## 1.0.12 改动：全量代码审计 + 2.4G 通用性复核

这一版不加功能，只做三件事：把冗余和"看着像有、其实没有"的东西清掉、把
**2.4G 协议层对陌生品牌的通用性**复核两遍并补强、然后重新出包。

### 1）删掉的冗余与孤儿代码（每一项都先确认调用方为零）

| 删掉的 | 为什么要删 |
|---|---|
| `BatteryCaps` 数据类 + `find_battery_value_caps()` | 全仓只做真值判断（`if caps:`），4 个字段（report_id/report_type/bit_size/logical_min/max）从没人读过；换成 `has_battery_usage(path) -> bool` |
| `DeviceInfo.pick_collection()` | 它会在"找不到精确匹配"时**随便给一个集合**，等于把不相干的集合交给厂商协议去写帧 |
| `HidDevice.write(data, timeout_ms=500)` 的超时参数 | IOHIDDeviceSetReport 是同步调用，这个参数从来没用过，留着会让人以为写入带超时 |
| `HidDevice.set_output_report()` | 与 `write()` 完全同义，只有调试脚本在用；脚本已改用 `write()` |
| `make_menu()` 包装函数 | 只是 `return GlassMenu(theme, parent)`，三处调用直接建类即可 |
| `TrayPopup.paintEvent()` | 空实现（`return`），Qt 默认的 paintEvent 本来就是空的 |
| `Theme.glass_field_bg` | 两个主题各赋值一次、全仓 0 次读取 |
| `app.py` 里的函数内 `import` | `Theme` / `system_is_dark` 提到模块顶部，不再每次切主题都重导入 |

顺手修了三处**注释与代码不一致**的地方（这类比死代码更误导人）：通知高度注释还写着
67/83（实际 69/85）、`find_battery_value_caps` 声称"只认 feature 元素"（代码根本没
按类型过滤）、`vibrancy` 的模块说明还叫"原生毛玻璃"（早已是 Clear 玻璃）。

### 2）卡片上的电池改用共用绘制函数

主窗口设备卡片的右下角电池原本是**第四份手画实现**（前三份分别是菜单栏图标、面板行、
通知横幅），填充比例、内边距、圆角都和别处不一样 —— 三处看着都是电池，细看形状不同。
现在它也用 `battery_pixmap()`，四处的电池完全一致；顺带把"休眠但有上次读数"的设备从
空电池改成按读数填充（与面板同一口径）。

### 3）2.4G 协议层的通用性（复核两遍）

目标：别人下载后插上**自己品牌的 2.4G 键鼠**，要么能读到真实电量，要么明确说
"这台设备的固件没有电量通道"，不能靠猜、也不能把不相干的帧写进别人设备。

**a. 标准 HID 电池通道补强（唯一与厂商无关的读法）**

原来只认 `UsagePage 0x06 / Usage 0x20`（Battery Strength）。现在认三族页面：

| 页面 / 用法 | 含义 |
|---|---|
| `0x06 / 0x20` | Generic Device Controls › Battery Strength（最常见） |
| `0x85 / 0x66` | Battery System › Relative State of Charge |
| `0x84 / 0x65`、`0x84 / 0x66` | Power Device › Absolute / Relative State of Charge |

并且修了两个会"读不到或读错"的点：

- **按逻辑范围折算**：同样声明 Battery Strength，有的固件按 `0~255` 上报。现在读
  `logicalMin/logicalMax` 折算成百分比（0~255 的 128 → 50%）；范围大得离谱的
  （例如把 mV 塞进这个元素）不硬算，只认 0~100 的原值 —— 绝不编数字。
- **Feature 元素豁免时间戳**：`IOHIDValueGetTimeStamp == 0` 表示"这个元素还没被上报
  过"，之前的实现一律跳过。但 Feature 元素是 GetValue 时**真的下发 GetReport 去取**
  的，取回来就是当前值、时间戳仍为 0 —— 这类设备以前永远读不到，现在能读（Input
  元素仍按时间戳判断，避免把"从没上报过"的 0 当成真实电量）。
- 连接方式按接口事实判：有厂商集合的当 2.4G 接收器，纯标准 HID 的当有线，不再一律写
  "2.4G"。

**b. 厂商协议不再"兜底挑集合"**

`BeiyingProtocol` 与 `Nordic54Protocol` 原来在找不到精确匹配时会退回"任意 19/64 字节
厂商集合" —— 一个结构完全不同的接收器也会收到 `0x13` / `0x72 0x07` 这两条帧。现在
统一走 `vendor_collections()`：**页 + 用法 + 输出长度**三者都必须对上，找不到就返回空、
报"不支持"。（Nordic 54 最多放宽到"同一个 usage 页、子用法不同的同方案固件"，因为
页本身就是方案签名，不会误伤别的品牌。）

**c. 陌生品牌先走只读通道**

`Protocol` 新增 `passive` 标记：标准 HID 电池、Realtek 被动监听都是**一个字节都不写**
的只读协议。扫描器遇到陌生品牌（型号表里没有、VID 也不认识）时，先跑这两条；确认都
没戏，才轮到要下帧的厂商协议。顺序反过来等于拿别人的设备当靶子试协议。

**d. 补一套离线单测锁住换算**

本机三台设备都走厂商协议，标准 HID 电池这条兜底通道**没有真实硬件可覆盖**，而它恰恰
是别人设备唯一能自动读到电量的路径。新增 `tools/test_battery_scale.py`（20 条断言）：
把 `_iokit` 换成只回答 logicalMin/Max 的桩，逐档验证 0~100 / 0~255 / 0~5000 / 1~100
四种范围与越界值，防"看着 30% 其实 90%"这种最难发现的错。

### 验证

| 项 | 结果 |
|---|---|
| 实机扫描（3 台设备） | `3554:FB3E` 17%（3565 mV，Compx/Nordic 52）、`046D:C53F` 90%（Logitech HID++）、`25A7:FA70` 未上报 —— 与 1.0.11 逐台一致，协议归属未变 |
| 离线自测 | 6 套全过（新增 `test_battery_scale`） |
| 静态检查 | `pyflakes app/ main.py tools/` 0 告警 |
| 界面实拍 | 卡片/面板/菜单栏/通知四处电池形状一致；18% 是短填充、90% 近乎填满 |

> 陌生品牌读不到电量时的表现：菜单栏面板与卡片会显示「未上报 / 不支持」，不会显示
> 一个猜出来的百分比。想让它支持，需要按 README 末尾的方法抓一条该设备的回包。

## 1.0.11 改动：清掉黑边、换成真正的透明玻璃、通知图标不再空心

七条反馈全部来自实拍截图，逐条对应到根因。

### 1）黑边的根因是「给顶层窗口加了图形阴影特效」

前两版一直在调 QSS，但问题不在样式表：`QGraphicsDropShadowEffect` 一旦挂在**顶层
窗口**上，Qt 会先把整块窗口（矩形）合成成位图、再对位图做高斯模糊 —— 因此圆角之外
必然露出一圈**方正黑框**。这一点用 A/B 定位确认：只留 `flags + QSS` 时四角干净，
一旦加上 `setGraphicsEffect` 就出现方框黑边。修复：全局删掉该特效，窗口不再有任何
自绘投影。

### 2）`QMenu` 换成自绘的 `GlassMenu`

`QMenu` 还有第二个坑：要圆角就必须靠 QSS 的 `background` + `border-radius`，而那层
底色是「矩形先铺满、再靠圆角裁」，边角再怎么调都留硬边；往 QMenu 的 popup 窗口里插
原生玻璃视图更糟 —— 实测窗口从 172×94 直接撑成 478×396，玻璃 frame 缩成 0×0。

现在换成 `Qt::Popup` 的普通 `QWidget`（`GlassMenu`），窗口里只有一块圆角玻璃，条目、
悬停高亮、分隔线全部 `paintEvent` 自绘；`Qt::Popup` 由系统负责「点别处就关」，
`Esc`/`↑`/`↓`/回车在 `keyPressEvent` 里处理，行为与原生菜单一致。实测 218×201 点，
四角干净、透出背后窗口。

### 3）玻璃要的是「透明」不是「磨砂」

`NSGlassEffectView` 有两个 style：`NSGlassEffectViewStyleRegular = 0`（磨砂，偏不
透明）、`NSGlassEffectViewStyleClear = 1`（透明玻璃，能看清背后画面）。这两个值是从
SDK 头文件 `NSGlassEffectView.h` 与 objc 方法列表双向确认的，`setStyle:` 可正常响应。
`vibrancy.Backdrop` 现在默认 `STYLE_CLEAR`，同时把染色大幅调淡（深色玻璃
`rgba(46,46,50,158)` → 下沿 `140`；浅色 `rgba(255,255,255,58)`），否则 Clear 也看不出
透。老系统上没有 `NSGlassEffectView` 时退回 `NSVisualEffectView`（Popover 材质），
那一路仍是磨砂 —— 系统只给了这个。

### 4）重命名不再弹窗，直接在卡片上改

删掉整个 `RenameDialog`。右键卡片 →「重命名设备…」→ 标题行原地出现 `QLineEdit`
（y=106、高 24，与 `paintEvent` 里标题的位置对齐），预填当前名字并全选；回车提交、
`Esc` 放弃、失焦提交、空串等于恢复默认。改名只发一个 `renamed(dev_key, name)` 信号，
写库仍走 `MainWindow._set_device_name`。

### 5）不要任何阴影

`NSWindow` 系统阴影也一并关掉：三个窗口（主窗口、面板、菜单/通知）都带
`Qt.NoDropShadowWindowHint`，面板里原先自绘的 16 层黑色投影整段删除。玻璃自己的边缘
反光还在 —— 那是玻璃的一部分，不是投影。

### 6）深色通知的文字与背景分不开

根因有两个：玻璃太透（背后亮色会直接透上来）、文字沿用了实色卡片的那套颜色。修：

- 通知单独用更实的底色：深色 `rgba(22,22,26,206)`、浅色 `rgba(255,255,255,84)`，
  不再铺纯白底；
- `Theme` 新增一组玻璃专用文字色 `glass_text` / `glass_text_dim` / `glass_text_faint`
  （深色 `#FFFFFF` / `#DCDCE2` / `#B4B4BC`，浅色 `#1D1D1F` / `#55555A` / `#7A7A80`），
  面板行、菜单、通知统一按「是否在玻璃上」取色；
- 窗口外观同步：`showEvent` 里 `set_window_appearance()`，否则深色主题下玻璃还是浅色的。

### 7）「空心电池」是因为 SF Symbols 只有 5 档

系统电池符号只有 `battery.0 / 25 / 50 / 75 / 100`，9% 只能落到 `battery.0` ——
一根全空的轮廓，放在通知里就像图标坏了。现在**不再取 SF Symbols**，改为自绘
（`native_icon.battery_glyph_pixmap`）：外轮廓 + 电极 + 按真实百分比填充
（`inner.width * level / 100`），充电时用 `CompositionMode_Clear` 在填充里「挖」出
透明闪电。菜单栏图标、面板行小电池、通知横幅三处**共用同一个函数**，形状与比例天然
一致。通知里的图标同时改成和菜单栏同一套形状（不再是绿色整块）。

### 验证（打包版实测）

| 项 | 结果 |
|---|---|
| 玻璃菜单（深/浅） | 218×201 点，四角干净、透出背后窗口、无阴影 |
| 电量面板（深/浅） | 322×294 点，玻璃、无黑框、电池实心（G304 90% 绿色） |
| 低电量通知（深/浅） | 340×69 点，圆角玻璃、文字可读；9% 是短填充、90% 近乎填满 |
| 卡片原地改名 | 输入框落在标题行、蓝框、文字预选中，无弹窗 |
| 扫描循环 90 秒 | 11 次回调、线程存活（有设备休眠时按 20 秒重扫，属设计行为） |
| 离线自测 | 5 套全过；`pyflakes app/ main.py tools/` 0 告警 |

> 重新签名后 `Input Monitoring` 授权会失效一次（TCC 与签名绑定）：菜单 →「输入监控
> 授权…」勾选本应用；设置页里找不到条目时，用「在 Finder 中显示本应用」把它拖进列表。

## 1.0.10 改动：多设备排版、右键菜单、低电量通知、重命名框

这一版全部来自实拍反馈，四处都属于「不是功能错、但用起来别扭」的问题。

### 1）设备超过 4 台时主界面不再把设置面板顶出去

旧实现把「摘要 + 卡片 + 设置面板 + 底栏」整块塞进一个外层滚动区。2 台设备时刚好
一屏；4 台两行还行；**6 台起卡片撑满屏幕，设置面板和底栏被推到折叠线以下**，用户
看到的是「设置不见了」而不是「可以滚动」。

现在分成两层：

- 卡片区有**自己的滚动视图**（`cards_scroll`），设备再多也只在这里滚；
- 设置面板和底栏是它的兄弟节点，**永远可见**；
- 列数随窗口宽度自适应：`_columns()` 按可用宽度算 `(宽+间距)/(240+间距)`，钳到 1~4
  列。660 点宽 2 列、820 点 3 列、1240 点 4 列（实测 x 坐标依次 60/312、14/266/518、
  98/350/602/854，都是居中排布）；
- 一台都没读到时**隐藏整块卡片区**，不再留一块 224 点高的空白。

实测（模拟 0/1/2/4/6/8 台）：

| 设备数 | 窗口高 | 列数 | 卡片区 | 设置面板 |
|---|---|---|---|---|
| 0 | 420 | — | 隐藏 | 可见 |
| 2 | 579 | 2 | 不滚动 | 可见 |
| 4 | 815 | 2 | 不滚动 | 可见 |
| 6 | 932（封顶） | 2 | 滚动 | 可见 |
| 8 | 932（封顶） | 2 | 滚动 | 可见 |

### 2）右键菜单：18 px 行高挤成「文字错乱」，且四角有灰黑方框

`QMenu` 在这套字体下每项只有 **18 px** 高，中文标签上下贴死，emoji 字形更高，
视觉上就是一行压一行；而 macOS 菜单项是 22~24 px。两处都改了：

- 新增 `apply_menu_style()`：13 点字体、`padding: 4px 16px 4px 12px`（实测项高 24）、
  圆角 8、选中态整条 accent blue、分隔线 1 px；卡片右键菜单与菜单栏右键菜单共用；
- 去掉 emoji（系统菜单不用 emoji 当图标，「✏️/📋/↩」反而增加了错位）；
- **黑角的真正成因**：给 QMenu 加 `QGraphicsDropShadowEffect` 时窗口仍是不透明的，
  Qt 先把整窗合成成一张纹理，投影的半透明像素被压成黑色 —— 四个圆角外面就多了
  一圈灰黑方框。三者必须同时具备：`WA_TranslucentBackground` + `FramelessWindowHint`
  + 投影。白底对照实测：只加投影 = 灰黑方框；三者齐全 = 干净圆角 + 自然投影。

### 3）低电量通知按系统横幅的真实尺寸重做

拿系统通知（`display notification`）截图当基准量：一条「标题 + 两行正文」的系统
横幅约 **339×69 逻辑点**，图标 30 点，左内边距 13。原来那版是 344×96、图标 38、
正文只有 10 点 —— 卡片比系统大一圈、字反而更小，右边还空出一大截，正是「太大、
留白太多、不像 macOS」。

现在：`W=340`，图标 30，正文按 `QTextLayout` 真实折行数决定高度（**单行 69 / 两行 85**），
超过两行二分截断加省略号。背景优先挂 `app/core/vibrancy.py` 的系统材质（Liquid Glass /
毛玻璃），只叠一层薄 tint，字压在真模糊上；拿不到材质才退回不透明底色。

> 这里踩到一个隐蔽 bug：`_fit_body()` 最初用 `_count_lines()` 判断是否需要截断，而
> `_count_lines()` 本身已经按 `MAX_LINES` 截断过，判据永远成立 —— 长正文一行不裁，
> 直接溢到卡片外面。改用未截断的 `_wrap_count()` 判断，并补了 `test_toast_layout.py`
> 守住（含「两行高度 85」「截断后以 … 结尾」「截断后仍只有两行」）。

### 4）重命名对话框换成自绘卡片，顺手干掉 Windows 味

`QInputDialog.getText()` 长着「Cancel / OK」按钮和系统默认标题栏，在一套 macOS 观感里
很突兀；带原生边框的窗口在 ad-hoc 签名的辅助应用下还有可能露黑边。

换成 `RenameDialog`（`app/ui/widgets.py`）：frameless + 透明背景 + 自绘 13 圆角卡片
+ 投影，四角是真透明区，不可能再出现黑边；按钮「取消 / 保存」按主题配色，`保存`
是 accent blue 的默认按钮（回车 = 保存、Esc = 取消）。

### 自测

`pyflakes app/ main.py tools/` 0 告警；新增 `tools/test_toast_layout.py`（12 项断言），
连同 `test_reported_name.py`（15 项）、`test_scanner_guard.py`（6 项）、
`test_single_instance.py`（4 项）全部通过。

## 1.0.9 改动：设备自报的名字/类型记下来，不再随休眠来回跳

1.0.8 让罗技接收器读出了电量、也按设备自报的 `DEVICE_NAME` 把「键盘图标」纠正成鼠标。
但那个纠正只作用于**当轮**的 `DeviceInfo`，而枚举每轮都会新建一个 —— 于是设备一休眠
（读不到名字的那几轮），类型就退回接口兜底判据、名字退回接收器产品串：

```
14:12:30  046D:C53F mouse    -> ok      pct=90 0.36s
14:13:15  046D:C53F keyboard -> sleeping pct=90 2.91s 接收器在线但无设备响应（设备可能休眠）
```

同一台鼠标在一分钟之内「自己变成键盘」，界面上就是鼠标图标闪回键盘、标题从
「G304 Lightspeed」跳回「USB Receiver」—— 电量还在（沿用上次读数），只有身份在跳。

修法是把学到的东西**记住**，而不是每轮重新猜：

- `app/engine/models.py`：新增 `_LEARNED_NAMES`（`device.key` → 自报名）。
  `apply_reported_name()` 校验通过后写进记忆表并立即应用；新增 `apply_learned_name()`
  专门负责回填。
- `app/engine/scanner.py`：`enumerate()` 在 `guess_kind()` 之后立刻 `apply_learned_name(dev)`。
  休眠那几轮读不到名字，但记忆表里有，身份不会再抖。
- 判定顺序仍然是「型号表 → 产品名关键词 → 接口兜底」，记忆表只在**已经读到过自报名**
  时覆盖兜底值；USB 直连设备的产品串（如 `PRO X SUPERLIGHT 2`）比自报名更准，
  `apply_reported_name()` 依旧拒绝覆盖。

实机对照（同一进程内，前后两轮枚举）：

```
枚举后 G304: keyboard | USB Receiver
学到的名字: {'046D:C53F': 'G304 Lightspeed Wireless Gaming Mouse'}
再次枚举（全新 DeviceInfo）: mouse | G304 Lightspeed
```

新增 `tools/test_reported_name.py`（15 项断言，不需要硬件）：兜底判据确实先判成键盘 →
自报名纠正为鼠标 → 下一轮全新 `DeviceInfo` 仍回填为鼠标 → 陌生设备不受影响 →
具体型号名不被覆盖 → 空名字不缓存。

> 重打包（ad-hoc 签名变了）会让「输入监控」的旧授权失效，这是 macOS TCC 的既定行为：
> 表现是设备显示「需要『输入监控』授权」。点窗口底栏的「去授权」或执行
> `tccutil reset ListenEvent com.vgn.2gbatterychk` 后重启应用，再在
> 「系统设置 → 隐私与安全性 → 输入监控」里把本应用打开即可。

## 1.0.8 改动：菜单栏图标放大到和系统图标同一尺寸 + 修好罗技 HID++ 读不到电量

这一版两件事：菜单栏图标尺寸对齐系统图标；以及接上罗技 G304（`046D:C53F`）后读不到
电量的问题 —— 后者是**真 bug**，罗技那条协议在实机上从来没读通过，只是之前没有罗技
设备插上来暴露而已。

### 一、罗技 HID++ 电量读不到：特性 ID 发成了小端

现象：插上 G304 的 Lightspeed 接收器，菜单栏/面板显示「USB Receiver」+「接收器在线但
无设备响应（设备可能休眠）」，日志里是 `046D:C53F keyboard -> sleeping pct=None 2.01s 无响应`。

用应用自己的 HID 层逐条打请求，抓到的原始回包（20 字节长报告）：

| 请求 | 回包 | 含义 |
|---|---|---|
| `11 01 00 0a`（ping 1 号槽） | `11 01 00 1a 04 02 …` | 设备在线，HID++ 2.0（协议 4.2） |
| getFeature `0x0001` 小端 `[01,00]` | `11 01 00 0a 00 00 …` | featureIndex = **0**（“没有这个特性”） |
| getFeature `0x0001` 大端 `[00,01]` | `11 01 00 0a 01 00 01` | featureIndex = **1** ✔ |
| getFeature `0x1000` 大端 `[10,00]` | `11 01 00 0a 05 00 00` | 电量特性在 **5** 号索引 ✔ |
| 读 5 号索引 function 0 | `11 01 05 0a 5a 32 00 …` | **0x5A = 90%** |

根因：HID++ 2.0 的 16 位数值是**高字节在前**（这一版之前的代码在解析电压时就是按大端
写的，却在发特性 ID 时写成了 `[feat & 0xFF, feat >> 8]`）。发小端时设备不报错，只是
老老实实回 `featureIndex=0`，于是被当成“这台设备没有电量特性”，退到 HID++ 1.0 寄存器
又拿到 `invalid sub-id`，最后归类成“休眠”。

顺带修掉的两个实机阈值问题（都是量出来的，不是拍的）：

- **超时**：无线设备唤醒后的第一个回包实测约 **1.0 s**（之后 ~0.05 s）。原来的 0.8 s
  会让每个新会话都误判成休眠，改成 1.2 s。
- **空槽位**：接收器里没配设备的位置**完全不回包**，只能靠超时放过。所以探测顺序改成
  「1 号槽给足 1.2 s → 有设备才问特性 → 2~6 号槽各 0.4 s」；插着接收器但没开鼠标时，
  一轮扫描只多花 2 秒多，而不是原来的 7 秒。
- `0x1000` 的充电状态在 **byte1**（0 放电 / 1 充电中 / 2 即将充满 / 3 已充满 / 4 慢充 /
  5 电池异常）。G304 装 AA 电池，这一位回 `0x32`（不在状态表里），所以只有落在合法
  范围才采信，否则退回看 byte2 —— 避免把不可充电的鼠标显示成“充电中”。

实测（`python3 main.py --diag`，G304 已配对）：

```
[046D:C53F] G304 Lightspeed (mouse)
  => status=ok percent=90 proto=Logitech HID++ detail=
```

顺带解决「罗技是鼠标却画了键盘图标」：接收器同时挂着键盘（`0x01:0x06`）和鼠标
（`0x01:0x02`）两个接口，只看描述符判类型必然二选一 —— 这只会被判成键盘。而 HID++ 2.0
的 `DEVICE_NAME`（`0x0005`）特性会直接报出设备名：G304 回的是 37 个字符
`"G304 Lightspeed Wireless Gaming Mouse"`。于是：

- 读到名字后写回 `DeviceInfo.dongle_name`（剥掉 `Wireless Gaming Mouse` 这类营销尾巴，
  显示成 `G304 Lightspeed`），并按名字里的关键词重判一次类型 → 卡片、面板、图标全都
  变成鼠标（`app/engine/models.py` 的 `apply_reported_name`）；
- 名字一次读到就按「通道路径 + 槽位」缓存（`_sync_device_name`），否则每轮扫描要多花
  4 个请求；
- 顺带修掉一个隐藏问题：`scan_once` 里 `state.info` 只在设备首次出现时创建，之后每轮
  枚举出的新 `DeviceInfo` 从不回写 —— 协议阶段补的信息（名字、类型）因此根本到不了
  界面。现在每轮都会 `state.info = dev` 刷新。

### 二、菜单栏图标：从 16.5×9 点放大到 27×13 点

起因是用户反馈「菜单栏图标还有偏小，没有和旁边的图标统一大小」。先按截图逐像素量
了一遍（单位是 @2x 物理像素，除以 2 才是逻辑点）：

| 菜单栏里的图标 | 可见尺寸 |
|---|---|
| 1.0.7 的电池图标 | 33×18 px = **16.5×9 点** |
| 微信 | 40×36 px = 20×18 点 |
| Wi-Fi | 34×24 px = 17×12 点 |
| 搜索 / 控制中心 | 25×25 / 26×26 px = 12.5 / 13 点 |

确实小了一档。查下来是**三层原因叠在一起**，缺一层都做不大：

1. **SF Symbols 自带透明留白**：pointSize=36 取出来的 PNG 是 62×29 像素，真正有
   笔画的只有 53×25 —— 四周那圈空白白吃掉了 15% 的宽度。
2. **Qt 的 macOS 托盘有硬上限**：`QIcon` 转 `NSImage` 时按 22×22 点取图。实测把
   目标宽度从 22 点一路加到 60 点，屏幕上始终只有 19 点宽，也就是说「把源图做大」
   这条路根本走不通，只会被等比缩回来。
3. **Qt 建的状态栏项是方形槽**：绕过 Qt 直接换成 27 点的 `NSImage` 之后，槽宽仍然
   固定，系统还是把图缩回 22 点。

对应的两步修正（`app/ui/native_icon.py`、`app/core/macos.py`）：

- **裁掉留白 + 钉死 @2x**：`_trim_transparent()` 按 alpha 包围盒裁掉四周空白，再按
  目标像素宽重采样、`devicePixelRatio` 固定 2.0。同样一个 22 点框，笔画从占 85%
  变成占满，可见尺寸多出约 19%；像素宽取 `点 × 2` 也正好是 1:1 直通，系统那层
  不再二次插值。
- **绕开 Qt 的 22 点上限**：`apply_status_icon()` 在 `setIcon` 之后沿 AppKit 视图树
  （`windows` → `contentView` → `subviews`）找到 `NSStatusBarButton`，直接换一张
  27×12.5 点的 `NSImage`；再用 objc runtime 的公开接口（`class_copyIvarList` +
  `object_getIvar`）读到状态栏项内部的 `_statusItem`，`setLength:(-1)`
  （`NSVariableStatusItemLength`）切成变长模式 —— 槽才会跟着图像宽度走。

安全性上的两个决定：**不用 KVC**（`valueForKey:` 碰到不存在的键会抛
NSUnknownKeyException，那是直接终止进程，try/except 拦不住），改成按名字遍历 ivar
且只接受 `@` 类型编码；**连类名都不比对**，只认「同时响应 `setImage:` 和
`setImagePosition:` 的视图」（Qt 的视图全是 QNSView，不响应这两个选择器）。任何一步
取不到就返回 `False`，画面退回 Qt 那张 22 点图 —— 只是偏小，不会空白也不会崩。

结果：**16.5×9 点 → 27×13 点**（宽 +64%、高 +44%），和 Wi-Fi（17×12）、控制中心
（13×13）落在同一尺寸档，笔画粗细也和系统图标一致。

打包版实测：

| 验证项 | 结果 |
|---|---|
| 屏幕上图标实测 | x 2056..2109 = 54×26 px = **27×13 点** |
| 左键点击 | 电量面板仍贴在图标正下方展开，横向圆心与图标差 4 点以内 |
| 右键 | 原生菜单 7 项齐全（打开主窗口… 退出） |
| 变长模式的副作用 | 无：刷新一轮、休眠↔唤醒切换图标后仍是 27 点 |
| 找不到按钮时的退路 | `apply_status_icon` 返回 `False`，Qt 的 22 点图继续显示 |

## 1.0.7 改动：全量代码审计、去冗余，并修掉两处真实缺陷

这一版不加功能方向，只做三件事：**把产品代码逐行读一遍**、删掉没有任何地方
使用的死代码/死字段、修掉审计中暴露的两个实际缺陷；同时按要求让主界面只列
「真的读到电量」的设备。已确认的交互与视觉（单窗口、贴图标弹出、毛玻璃、
授权引导、低电量互斥）一律不动。

### 精简掉的东西（都有「全仓零引用」的证据，不是凭感觉删）

| 类别 | 内容 | 为什么是孤儿 |
|---|---|---|
| 从未被连接的方法 | `BatteryApp._on_alert_toggled` | 低电量开关真正连的是 `MainWindow._on_alert_toggled`；App 里这份从没被 `connect` 过，只是同名重复 |
| 恒真的判断 | `BatteryScanner._is_relevant()` | 空实现 `return True`，调用处写成 `if …: append`，等于每轮多走一次函数调用 |
| 从未被读取的属性 | `BatteryScanner.busy`、`HidInterfaceInfo.device_key`、`DeviceInfo.display_name` | `grep "\.busy"` 等均为 0 次；后者还与 `DeviceState` 上注入的同名属性混淆 |
| 从未被读取的字段 | `BatteryReading.full` / `.ts`、`DeviceState.last_query`、`SegmentedControl._theme` / `._values`、`TrayPopup._updated_at`、`MainWindow._autostart_real` | 只写不读。`full` 删掉后 3 处 `full=…` 实参一并清掉 |
| 从未生效的常量 | 9 个协议类上的 `priority`、`LogitechHidppProtocol.STATUS_LEVELS`、`models.KIND_LABELS` | 协议顺序一直由 `PROTOCOLS` 列表决定，`priority` 数字没有任何代码读取 —— 留着会让人以为「95 比 90 优先」是生效规则。现已改为在 `PROTOCOLS` 上方注释真实顺序语义 |
| 给不存在的控件写的样式 | `theme.stylesheet()` 里的 `QComboBox` / `QSpinBox` / `QCheckBox`，以及只服务于它们的 `card_bg_solid` | 设置项全部是自绘 `SegmentedControl`，应用里没有这三个控件 |
| 重复实现 | `Backdrop.ensure()` 与 `attach()` | 两者开头判定完全相同；`attach()` 本身幂等，删除 `ensure()` 由调用处直接 `attach()` |
| 无人调用的接口 | `HidDevice.get_input_report()` | 0 引用（`get_feature` 才是唯一在用的） |
| 包级转发 | `app/core` / `engine` / `hid` 的 `__init__.py` re-export | 全仓都用 `from app.engine.models import …` 这种显式子模块导入；包级转发没人用，却有副作用：`import app.engine.models` 会连带加载整条协议栈（IOKit / CoreGraphics 的 CDLL） |
| 重复的局部导入 | `app.py` 里 6 处 `from app.ui.toast import Toast`、`main_window` 里的 `QInputDialog` / `QApplication`、`widgets` 里的 `QMenu` | 全部提到模块顶部，一处导入 |
| 无效查找 | `_rebuild_styles()` 里的 `findChild(SegmentedControl, attr)` | `SegmentedControl` 从没设过 `objectName`，`findChild` 恒返回 `None`，永远走后面的 `getattr` 兜底 |
| 冗余写法 | `getattr(s, "display_name", None)` ×3、`_auto_height(n_cards)` 的未用参数、`collections.append(x) if c else None`、`"2.4G" if conn != "USB" else "USB"` | 分别改成显式字段（`DeviceState.display_name`）、去掉参数、`if` 语句、直视的 `"USB" if …` |

合计：产品代码（`app/` + `main.py`）从 **5748 行降到 5553 行**，净减 195 行 ——
这已包含下面两处修复新增的约 30 行防御与说明，实际删除的冗余约 225 行。

### 修掉的缺陷 1：面板高度按上一轮缓存算（会裁掉内容）

`set_states()` 重建行之后立刻 `_fit()`，但此时两层布局都还没重算 `sizeHint`：

- `_Row` 只调了 `setFixedHeight(56)`，`sizeHint()` 仍是 `(-1, -1)`；
- `rows_host` 的尺寸缓存没有向上传播到面板布局。

实测按「空 → 1 行 → 4 行」顺序重建，面板高度得到 **178 / 122 / 152**（1 行比空还矮、
4 行比 1 行只高 30），正确值应为 146 / 146 / 314。修法两处：`_Row.sizeHint()` 报出
真实尺寸；`_fit()` 里先 `_rows_layout.activate()` + `_rows_host.updateGeometry()`，
再激活面板布局。修复后实测 **146 / 146 / 202 / 314**，随行数单调递增。

### 修掉的缺陷 2：无效 `winId` 会直接终止进程（不是 Python 异常）

`set_window_appearance()` / `set_window_level()` / `activate_window()` 三处各自写了
「取 NSWindow」的代码，都对 `winId()` 直接发 `[view window]`。当 `winId` 不是真正的
NSView（离屏平台、原生窗口尚未创建）时，objc 抛 `NSInvalidArgumentException` 并
**abort 整个进程** —— try/except 拦不住 Objective-C 异常。

修法：新增 `_window_of()`，先 `respondsToSelector:` 问一句再取 `window`，三处共用。
同一族里还有两处签名错误一并修掉：`_send()` 的 `restype` 是 **keyword-only**，把返回
类型写成位置参数会让第一个实参按错误的类型传（`self` 指针被截断 → SIGSEGV）；
`become_accessory_app()` 里 `activationPolicy` 的 `self` 被声明成 `c_long`（64 位上
宽度碰巧相同才没出事）。这两处现在都有注释说明。

### 主界面只列「真的读到电量」的设备

主窗口的卡片不再显示读不到电量的条目（固件未上报、未授权、无响应）。判据是
`reading.percent is not None`：**休眠但沿用上次读数的设备仍然显示**（那是真数据，
不是占位）。配套三点：

- 授权入口仍按**全部**设备判断 —— 否则唯一那台设备被过滤后，「去授权」按钮会跟着
  消失，用户就卡在没有任何线索的状态里；
- 副标题与底栏按「有没有设备 / 有没有电量」分开措辞：全是读不到的设备时说
  「N 个设备暂无可读电量数据」，而不是「未检测到 2.4G 设备」；
- 菜单栏面板仍保留完整条目（含「固件未上报电量」「系统未授权」），它是排查入口。

### 验证

| 项目 | 结果 |
|---|---|
| `python3 -m pyflakes app/ main.py tools/` | 0 告警 |
| `python3 -m compileall app main.py tools` | 通过 |
| `tools/test_scanner_guard.py` | 15 项全过 |
| `tools/test_single_instance.py` | 4 项全过 |
| 面板高度（空 / 1 / 2 / 4 行） | 146 / 146 / 202 / 314，单调递增 |
| 授权行显隐、重复同批状态 | 无授权显示 / 有授权隐藏；高度稳定 290 → 290 |
| 主界面过滤（5 个场景） | 混合设备只列 2 台、全读不到时 0 卡片、设备消失时卡片移除、未授权入口仍在 |
| 真实启动（源码 `--tray`） | 「输入监控授权：granted」→ 扫描到 2 台设备，日志正常、无异常 |
| 打包产物 | `dist/2.4G Battery Check.app`，`CFBundleVersion=1.0.7` |

## 1.0.6 改动：面板换成系统原生毛玻璃，字体与按钮按 macOS 26 重做

1.0.5 的面板已经是单窗口、真控件，但底色仍是 `QPainter` 画的实色 —— 摆在
macOS 26 的系统弹窗旁边显得"平"。这一版把玻璃交给系统画，自己只叠一层薄色
和边缘反光。

| 项目 | 1.0.5 | 1.0.6 |
|---|---|---|
| 背景 | `QPainter` 实色圆角矩形 | 背后挂 `NSGlassEffectView`（macOS 26 Liquid Glass）；老系统回退 `NSVisualEffectView` 的 popover 材质；系统材质拿不到才退回实色 |
| 玻璃从哪来 | — | 新增 `app/core/vibrancy.py`：ctypes 直调 AppKit，把材质视图插到 Qt `contentView` **下面**（`addSubview:positioned:NSWindowBelow`）。Qt 窗口本来透明，内容就盖在玻璃上。不引入 pyobjc，依赖仍只有 PySide6 |
| 圆角 / 缩放 | 自绘 12 pt 圆角 | 16 pt 圆角：`NSGlassEffectView` 用 `setCornerRadius:` + `setClipsToBounds:`，`NSVisualEffectView` 靠 layer 的 `masksToBounds` 裁；`setAutoresizingMask:` 随窗口尺寸自适应 |
| 玻璃上的色 | 一整块实色 | 上浅下深的薄色渐变 + 上缘亮／下缘透的 1 px 边缘反光；浅色 alpha 150/126、深色 180/162（从 200 扫到 24 后取的既能压住壁纸花纹、又不糊字的一档） |
| 字体 | 系统字体 + 单一 `bold` | `.AppleSystemUIFont`（SF Pro，中文自动回退苹方）+ 字重层级：标题/设备名 DemiBold 600、正文 Medium 500、副标题 Regular；电量数字开 `tnum` 等宽，百分比跳动时不会左右抖 |
| 按钮 | 通用圆角按钮 | 26 pt 高胶囊（圆角 13 pt）：主操作「显示主界面」用系统强调色上下渐变（浅 `#0A84FF→#0062CC`、深 `#2E9BFF→#0060DF`）做出厚度；「立即刷新」是半透明玻璃胶囊，hover / pressed 各有独立配色；授权提示是橙色文字按钮，不抢主操作 |
| 主题切换 | 只换 Qt 颜色 | 同时 `NSWindow.setAppearance:` 通知系统材质换明暗，玻璃与文字亮度一起变，不会出现「白玻璃配深色字」 |
| 浮层互斥 | 只管「主窗口 ↔ 面板」 | 低电量通知也纳入：通知和面板都从屏幕顶部展开（通知 `top+8`、面板 `top+6`），打开面板／右键菜单前先 `Toast.dismiss_all()`；面板可见期间低电量只记为「已阅」而不弹通知，关掉面板也不补弹一堆积压的提醒 |
| 弹出位置 | `geometry()` 失效就退回屏幕右上角，看着像通知横幅 | **贴着菜单栏图标正下方展开**：优先 `QSystemTrayIcon.geometry()`，失效时用点击那一刻的鼠标位置（`QCursor.pos()`，点图标时鼠标就在图标上）兜底，不再退回右上角；同时修掉旧代码多算 16 点 `_SHADOW` 造成的整体右偏。实机复核：图标中心 `x=1082`、面板本体中心 `x=1081` |

踩过的几个坑（都留在代码注释里）：

- `objc_msgSend` 的 `argtypes` 必须写满 **self + _cmd + 全部实参**；少写一个，
  selector 指针会被按 32 位 int 截断，直接 SIGSEGV。`vibrancy.py` 因此按签名
  分成 `_getId` / `_setInt` / `_setFloat` 几个入口，不给"漏填"留机会。
- `NSRect` 是 4 个 `double` 的结构体，必须**按值**传给 `initWithFrame:`。
- `NSVisualEffectView` 的模糊画在自己的图层上，圆角只能靠 layer 裁，否则
  四个方角会露在圆角面板外面。
- `show()` 之前先挂一次玻璃、显示后再 `attach()` 一次：Qt 要等真正显示才把
  NSView 挂上窗口，只挂一次的话第一帧会闪一下不透明兜底色。
- `set_states()` 重建设备行后要立刻 `row.show()` 再 `_fit()`：新建子控件默认
  隐藏，布局会当空跳过，当场算出的高度是旧的，两行设备会被裁成 0 行。
  （1.0.7 进一步修好：`_fit()` 里还要先 `activate()` 行布局、让 `_Row` 报出
  真实 `sizeHint`，否则读到的仍是旧缓存 —— 详见 1.0.7 章节。）

验证：`pyflakes app/ main.py tools/` 零告警、`tools/test_scanner_guard.py`
15 项全通过；macOS 26.7.4 实机在浅／深两主题下确认了玻璃透视、圆角与边缘
反光、两行设备与授权态高面板、二次打开、点击「立即刷新」的即时反馈。

## 1.0.5 改动：一个窗口、一个面板、一套 macOS 观感

| 项目 | 之前 | 现在 |
|---|---|---|
| 界面数量 | 点菜单栏图标出「电量面板」，主窗口又另开一个，右上角两块界面叠在一起 | **同一时刻只有一个窗口**：点图标=面板；面板底部「显示主界面」=面板关闭、主窗口打开 |
| 面板结构 | 整块 `QPainter` 手绘，行高/文本宽度写死，按钮画在画布上 | `QVBoxLayout` + 自绘行 + 真正的 `QPushButton`，高度随设备数自适应，长名字 `elidedText` 省略 |
| 面板观感 | 无投影、圆角小、行内没有电池符号 | 12 pt 圆角 + 逐层叠加的柔和投影 + 1 px 边框；每行右侧是「染色 SF 电池符号 + 电量数字」（`battery_pixmap()`，按电量绿/橙/红染色） |
| 菜单栏左键 | 系统菜单和面板同时弹（`setContextMenu` 会让左键也弹菜单） | 左键**只**出面版；右键（`Context`）才弹原生菜单 |
| 「立即刷新」悬停 | 弹出 QToolTip，深色主题下是白方块 | 提示气泡整套去掉（`_apply_tooltip_style`、`setToolTip`、主题里的 `QToolTip` 规则一并删除） |
| 授权页找不到应用 | 只跳设置页，用户面对空列表 | 跳设置页 + 气泡说明「点 ＋ 添加」，菜单新增「在 Finder 中显示本应用」 |

授权排查结论（`log show --predicate 'process == "tccd"'` 实测）：ad-hoc 签名的开发者
版本，`IOHIDRequestAccess` 只会拿到 `AUTHREQ_RESULT authValue=0`，**不会往
`/Library/Application Support/com.apple.TCC/TCC.db` 写登记**，所以「输入监控」列表里
根本没有这一项可勾。用 `tccutil reset ListenEvent` 之后更是一条都不剩。唯一的办法是
在设置页点「+」手动把 `.app` 加进去 —— 这是 macOS 的行为，不是本应用的问题。

## 1.0.4 改动：菜单栏只留一个系统电池图标 + 授权流程自治

| 项目 | 之前 | 现在 |
|---|---|---|
| 菜单栏图标 | 键盘/鼠标/耳机各占一个，形状是自绘剪影 + 电量弧 | **只留一个**，图案直接用 macOS 系统电池符号（`battery.100/75/50/25/0`，充电时是 `battery.100.bolt`），按所有设备里最低的那档电量显示 |
| 图标尺寸 | 自绘，22 点画布 | 符号按 26 点取图（44×22 像素），`devicePixelRatio` 恰好 2.0，一个像素对一个物理像素 |
| 无读数时 | 灰环 | 空电池符号 + 35% 不透明度，和真正的 0% 区分开 |
| 授权后生效 | 用户自己关掉再开 | 轮询授权状态，检测到 granted 先补扫一轮；若仍被拒则自动重启自身 |
| 勾选失效 | 只能手动删条目 | 菜单「重新申请授权（勾选失效时用）」→ `tccutil reset ListenEvent` + 重新申请 + 跳设置页 |
| 界面提示 | 只有一句话 | 底栏那句说明旁边多一个「去授权」直达按钮 |

取系统符号走 AppKit（`NSImage.imageWithSystemSymbolName:` → `NSImageSymbolConfiguration`
→ `NSBitmapImageRep` 转 PNG），全程 ctypes，没有引入 pyobjc。

顺带清掉的死代码：`_make_kind_icon`（112 行自绘图标）、`kind_trays` 多图标体系、
`AppSettings.tray_show_percent`（菜单栏不再显示数字，这个开关已无意义）。

## 1.0.3 修复：菜单栏图标只有一半大 + 提示框是直角白块

| 问题 | 原因 | 处理 |
|---|---|---|
| 菜单栏图标明显比旁边的微信小一圈 | `QPixmap(22, 22)` 没声明 `devicePixelRatio`，Retina 屏上被当成 22 个**物理像素**，折算只有 11 点 | 按 2 倍绘制（44×44）再 `setDevicePixelRatio(2)`：视觉仍是 22 点，物理 44 像素，尺寸正确且边缘清晰 |
| 键盘图标更小，几乎看不出是键盘 | 键盘天生宽扁，原外框只有 15.2×7.4 点，高不到方形图标的一半 | 外框撑到 18.2×11.2、键帽排三行、外环贴到 1.4 点边距，内容占满 19 点 |
| 1.0.3 时「立即刷新」悬停提示是直角白方块 | `QToolTip` 是**独立顶层窗口**，不继承主窗口的样式表，只在 `MainWindow` 上设 QToolTip 规则等于没设 | 样式设到 `QApplication` 上（选择器只写 QToolTip，不影响其它控件），按主题给 7px 圆角、细边框、6×10 内边距、12px 字号，主题切换时同步刷新 |

## 1.0.2 修复：打包版「永远休眠」的真正原因

**根因不是设备休眠，是系统没给「输入监控」授权。**

同一个 `FF02:0002` 集合，在终端里跑 `python3 main.py` 能正常读写（`IOHIDCheckAccess` = granted，
因为终端此前已被授权），但打包成 `.app` 后 `IOHIDDeviceOpen` 直接返回 `0xE00002E2`
（`kIOReturnExclusiveAccess`）。这个名字说的是「设备已被独占」，很容易被误读成休眠或
被别的程序占着 —— 实际是系统事件系统替用户握着设备，等应用拿到「输入监控」授权才放手。

排查过程中的硬证据：

- 同一时刻，`.app` 打不开，终端里 `HidDevice(path)` 一次成功 → 不是设备被占用；
- `.app` 日志里 `IOHIDDeviceOpen 失败: 0xE00002E2`，且三次重试都是同一返回码 → 不是偶发；
- 设备醒着时（30 秒收到 397 个上行报告）连发 47 次查询，**47 次全部回包** →
  协议本身完全没问题，之前所有「休眠」判断都是被权限问题误导的。

改了什么：

| 位置 | 改动 |
|---|---|
| `app/hid/core.py` | 新增 `input_access()`（`IOHIDCheckAccess`）、`request_input_access()`（`IOHIDRequestAccess`）、`HidAccessDenied` 异常；打开失败若返回 `0xE00002E2`/`0xE00002D6` 抛专门的异常，不再混进「设备休眠」 |
| `app/engine/models.py` | 新增状态 `ST_NO_ACCESS`，与「休眠」「未上报」「无响应」并列 |
| `app/engine/scanner.py` | 读不到时先看授权状态：没授权一律归因为「需授权」，绝不显示成休眠；每台设备每轮写一行 INFO 日志（状态/耗时/原因），打包后没有终端也能追溯 |
| `app/ui/widgets.py` | 卡片右侧文案 `需授权` |
| `app/ui/main_window.py` | 底栏直接给出路径：「需要在『系统设置 › 隐私与安全性 › 输入监控』中允许本应用」 |
| `app/ui/app.py` | 启动时主动申请一次授权；菜单栏加「输入监控授权…」直达设置页 |
| `main.py` | 日志文件级别由 WARNING 提到 INFO（打包后日志是唯一线索） |

### 首次运行必须做的一步

打包版第一次运行时，系统不会主动弹窗，只会静默拒绝打开 HID 设备，界面显示「需授权」。
而且**列表里通常没有本应用可勾**（见 1.0.5 一节的 tccd 日志），所以要这样做：

1. 点面板里的「去「输入监控」授权」，或菜单 →「输入监控授权…」，跳到该设置页；
2. 列表里没有本应用时，点列表左下方的 **「+」**，选中 `2.4G Battery Check.app`；
3. 开关打开后回到应用（程序会在 2 秒内检测到并自动重启一次，让授权对已打开的设备生效）。

勾选后点「立即刷新」即可（若仍不行，退出重开一次）。这一步是 macOS 的硬性要求，
任何要读 HID 原始报告的软件（Stats、BatteryHarbor 等）都一样。

## 1.0.1 修复

| 问题 | 原因 | 处理 |
|---|---|---|
| 鼠标醒着也不显示电量 | 无线外设静置两三秒就休眠，只有被操作后的那几秒才回包；靠 20/60 秒定时轮询基本撞不上这个窗口 | 新增输入活动监测线程（`CGEventSourceSecondsSinceLastEventType`，按事件类型分别采样，无需任何权限）：从静止转为操作的那一下**立刻**补扫，操作期间每 1.5 秒重扫；另外「一个字节都没收到」时不再空耗 3 轮重试，单轮耗时从 5.5 秒降到 1.7 秒，才来得及在窗口内重试 |
| 查询窗口内只写一帧 | 设备刚被唤醒时接收器手上可能还没有待发帧，一帧写空就整轮落空 | 窗口内每 400 ms 补发一次查询帧（只读的状态查询，重复下发无副作用） |
| 「立即刷新」点了没反应 | ① 后台空转吃满一个核，GUI 抢不到 GIL；② 正赶上扫描时唤醒信号被吞；③ 界面零反馈 | ① 修掉 run loop 空转（见下）；② 刷新改成「必定再扫一轮」的待办标记，扫完立刻接一轮；③ 按下后按钮变「刷新中…」、底栏显示「正在刷新…」，读到结果自动恢复 |
| 单线程 95% CPU、机身发烫 | 在 Python 线程里 `CFRunLoopRunInMode(mode, 0.05, False)` **不按超时阻塞**，而是立刻返回 `kCFRunLoopRunHandledSource`（实测 30 秒 1400 万次调用） | 泵循环自己补节拍：这一跳没真正等到东西就 sleep 5 ms。实测 76% → 0.6% |
| 设备可能一直挂在 run loop 上 | 同一接口被重复 open 却只 close 一次，输入报告持续唤醒 run loop | `_Device` 对 open/close 做引用计数；并且扫描绝不并发两轮（两线程抢同一 HID 句柄会让 open/close 失配） |

## 界面

| 主界面（浅色） | 主界面（夜间） |
|---|---|
| ![浅色](docs/macos_main_light.png) | ![夜间](docs/macos_main_dark.png) |

| 托盘电量面板（浅色） | 托盘电量面板（夜间） |
|---|---|
| ![托盘面板浅色](docs/macos_popup_light.png) | ![托盘面板深色](docs/macos_popup_dark.png) |

菜单栏图标（白色模板图，随系统亮/暗自动反色）：

![菜单栏](docs/macos_menubar.png)

以上都是本机真实扫描结果截图（电量数值不 mock）。主窗口与菜单栏图由
`tools/shot_macos.py` 生成；两张托盘面板图改用 `screencapture` 抓**窗口服务器
真正合成的画面** —— `QWidget.grab()` 只渲染 Qt 自己画的内容，抓不到插在
NSView 层的 `NSGlassEffectView`。因此图里能透过玻璃看到当时桌面上其它窗口
被模糊后的内容，那是系统毛玻璃的真实表现，不是界面画脏了。

## 运行

```bash
python3 -m pip install PySide6          # 唯一依赖
python3 main.py                         # 托盘 + 主窗口
python3 main.py --tray                  # 静默：只驻留托盘（开机自启使用）
python3 main.py --demo                  # 演示模式：不碰硬件，只看界面
python3 main.py --diag                  # 诊断：打印枚举结果与协议探测
python3 main.py --debug                 # 详细日志
```

- 日志：`~/Library/Logs/2.4GBatteryCheck/app.log`
- 设置：macOS 偏好设置（`QSettings`，落在 `~/Library/Preferences`）
- 开机自启：写 `~/Library/LaunchAgents/com.vgn.2gbatterychk.plist` 并 `launchctl bootstrap`
- 单实例：`~/Library/Application Support/2.4GBatteryCheck/instance.lock` 上的 `flock`

打包用同目录的 `2.4G-Battery-Check.spec`（生成标准 `.app` bundle）：

```bash
python3 -m PyInstaller 2.4G-Battery-Check.spec --noconfirm --clean
# 产物：dist/2.4G Battery Check.app
```

`.app` 为 ad-hoc 签名（`codesign_identity=None`），每次重新打包签名都会变，
首次启动若被系统静默拒绝读 HID，按上文「首次运行必须做的一步」在
「输入监控」里点「+」重新添加本应用即可。（1.0.8 实测：重新打包后旧条目仍在列表里
但开关是灰的/不生效 —— 先在「输入监控」里把 `2.4G Battery Check` 这一条删掉再重加，
或者执行 `tccutil reset ListenEvent com.vgn.2gbatterychk` 只重置本应用这一项，
然后重开应用；应用检测到授权到位会自动重启一次，菜单栏图标随即恢复读数。）Windows 版为**单文件包**写的临时目录
清理逻辑（`temp_cleanup.py`）已随其它 Windows 专有代码一并删除 —— `.app` 是
标准 bundle，不会产生 `_MEI*` 解压目录，留着只是不会被执行到的死代码。

## 功能

- 真实电量：百分比、充电状态、电池电压
- VGN 键盘/鼠标协议：Evision（`320F:xxxx`）、Compx/Nordic 52（`3554:FB3E` 等）、
  Nordic 54、VGN Ry Feature、Beiying
- 通用协议：罗技 HID++、Keychron Ultra-Link、Realtek 推送、标准 HID 电池用法
- **通用化**：不锁厂商 ID，任意品牌插上都能被识别（见下节）
- 主窗口：原生标题栏 + 不透明实色底（不用 QPainter 叠 alpha 的"假玻璃"）；托盘面板：系统原生毛玻璃（macOS 26 Liquid Glass，老系统回退 popover 材质，再回退实色）；浅色/夜间/跟随系统
- 托盘常驻：菜单栏一个电池图标，左键在**图标正下方**弹出电量面板，右键原生菜单；面板里可切换回主界面
- 主界面只列**真的读到电量**的设备（休眠沿用上次读数的也列）；读不到电量的条目只在菜单栏面板里显示原因，作为排查入口
- 定时刷新、低电量提醒、设备重命名、单实例

## 通用化：换成别的品牌也能用

早期版本按 VID/PID 白名单匹配，换个牌子就哑了。现在三层都拆掉了厂商锁：

**1. 协议匹配只看通道形状，不看厂商 ID。** `protocols.py` 里所有协议的 `matches()`
只判断「设备上有没有符合该协议特征集合」——比如 Compx/Nordic 52 只要求存在一个
17 字节的 feature 集合，Nordic 54 要求 64 字节输出集合，Evision 看 usage page。
`VIDS = (...)` 这类常量已全部删除，所以同协议的贴牌产品（不同 VID）一样能命中。

**2. 不认识的外设先走标准 HID 电池，再考虑厂商协议。** 对不在型号表里的设备，
`GenericBatteryProtocol` 按**报告描述符**找 UsagePage `0x06` / Usage `0x20`
（Battery Strength），用 `IOHIDDeviceGetValue` 直接读——这是 HID 规范定义的位置，
任何按规定上报的固件（罗技、雷蛇、Keychron、各种公版方案）都能读到百分比。
它只读、不写帧，不会拿陌生设备当靶子试私有协议。读不到才按顺序试厂商协议。

**3. 枚举阶段就过滤，不再靠白名单放行。** `_is_candidate()` 的判据是
「已知型号 / 有厂商集合且像外设 / 有标准电池用量 / 名字含 2.4g、receiver、dongle、
wireless、无线、接收器」，RGB 灯控这类没电池的 HID 设备会被排除。

**读不到时如实说读不到，而不是假装。** 陌生设备连续 5 轮没有任何回包，才把
「休眠」改判成「未收到电量回包（协议不匹配或固件未开放）」；已知型号（自己这台
鼠标）静置休眠属于正常状态，永远显示「休眠」。

> 本机只有 VGN 鼠标与新盟键盘两台设备，其它品牌未能实机验证。上面的通用路径是
> 按 HID 规范与协议特征实现的，不宣称"已测试过所有品牌"；合规固件应当能读到，
> 不合规的会如实显示「未上报」。

## 产品图

`3554:FB3E`（DragonFly F2 Pro Max）在卡片与菜单栏面板里显示官方外观图；
其余型号仍用手绘插画兜底。产品图放在 `app/resources/` 并按 `VID:PID` 登记在
`app/ui/widgets.py` 的 `_ICON_MAP` 里，加新图不必改代码逻辑。

白底厂商图需要抠成透明 PNG（卡片在深色主题下是深底，白底图会露白框）：

```bash
python3 tools/make_photo_icon.py <产品图.webp|png|jpg> photo_xxx.png
```

工具只用 PySide6，不需要 PIL / numpy。做法是在 800px 上算背景遮罩，**再把遮罩
平滑缩放成 alpha** —— 直接在显示尺寸硬切 0/255 会得到一圈台阶状锯齿；先出
0/255 遮罩、再面积平均缩到 320px，边缘才是抗锯齿的自然过渡。
「背景白」的门槛取 250（不是 242）：银白机身的侧键高光也接近纯白，门槛一松，
洪水填充会顺着高光啃进机身，抠出个缺口。


## 与 Windows 版的差异

| 项目 | Windows 版 | 本移植版 |
|---|---|---|
| HID 访问 | `setupapi.dll` + `hid.dll`（ctypes） | IOKit `IOHIDManager`/`IOHIDDevice`（ctypes，无第三方库） |
| 枚举粒度 | 一个顶层 collection 一个路径 | 一个 USB 接口一个 `IOHIDDevice`（多个 collection 合并）→ 自己解析 `ReportDescriptor` 还原集合视图 |
| 窗口外观 | 无边框窗口 + `dwmapi` 亚克力/圆角 | 主窗口：**原生标题栏**（左上交通灯、可全屏）+ 不透明底色；托盘面板：`NSGlassEffectView` / `NSVisualEffectView` 真毛玻璃；`NSWindow.setAppearance:` 跟着主题切深/浅 |
| 托盘图标 | 彩色电量环 | 菜单栏**模板图**（`QIcon.setIsMask`），随系统亮/暗自动反色 |
| 通知 | 右下角自绘弹窗 | 右上角通知横幅（macOS 风格） |
| 进程形态 | 有任务栏窗口 | `NSApplicationActivationPolicyAccessory`：只在菜单栏，不占 Dock、不抢焦点 |
| 空闲检测 | `GetLastInputInfo` | `CGEventSourceSecondsSinceLastEventType` |
| 深色模式 | 注册表 `AppsUseLightTheme` | `CFPreferencesCopyAppValue(AppleInterfaceStyle)` |
| 开机自启 | 注册表 `Run` 项 | launchd LaunchAgent |
| 单实例 | 命名互斥体 | `fcntl.flock` |
| 字体 | Segoe UI | 系统 UI 字体（`.AppleSystemUIFont`，中文回退苹方） |
| 屏蔽 Win 键（游戏模式） | 有 | **已移除**：macOS 没有 Win 键，整套实现与设置项一并删除 |
| 日志目录 | `%LOCALAPPDATA%` | `~/Library/Logs` |

## 已知限制（实测结论，不是推测）

**`25A7:FA70`（新盟 XM-RF87）读不到电量。** 这个接收器固件不回报电量，
穷尽验证过（下列每条都有脚本与日志，不是推测）：

1. **Feature 报告全表扫描**（`0x00`~`0x2F`）：只有 `0x00 / 0x06 / 0x07 / 0x08 / 0x09`
   能读，其中仅 `0x06` 带非零内容 —— `[命令回显] 02 00 00 00 1c 23 17`；
2. **逐 ID 写入后读回**：只有 `0x06` 的首字节回显命令，其余 7 字节恒定；
3. **命令 `0x00`~`0x0F` 全扫**：写完立即读、并持续采样 6 秒，尾部 7 字节始终不变
   （排除"应答延迟"这一可能）；
4. **帧长 8 / 16 / 17 字节**（含按 Linux `hid-compx` 驱动的约定算的校验和
   `(0x55 - sum(bytes 0..15)) & 0xff`）：`SetFeature` 全部返回 `kIOReturnSuccess`，
   但**没有任何 input 应答**（该驱动要求 17 字节，本机 FF02 只有 8 字节，故不适用）；
5. **6 个输入集合同时监听**（含 `FF01:0000` 应答通道、`0x0C` consumer、
   `0x01:0x80` system control）：只收到键位报告；
6. **键盘 Output 报告**（`0001:0006`，out=2）逐条命令试写：零回包；
7. **标准 HID 电池用法**（UsagePage `0x06` / Usage `0x20`）：遍历全部元素
   （含 input 元素，不限 feature）均未命中；
8. **IORegistry 属性**：设备节点上不存在任何 `Battery*` 属性；
9. **改变设备真实状态**：敲键（日志中可见 `G/H/J/Esc` 键位报告）、插拔充电线、
   键盘断电重启后再敲键 —— 以上四种状态下 `0x06` 尾部三字节**全程无变化**，
   证明 `1c 23 17` 是固件/配置信息，不是电量；
10. **有线模式**：用 USB 线直连时键盘本体是另一个设备 `258A:002A`（Sino Wealth
   主控）。导出了它的全部 HID 元素：只有 `FF00` 厂商配置块（含一个 1921 字节的
   feature 报告，读取返回 `kIOReturnNotPrivileged`，属于灯效/宏配置区，本程序
   不会去写它），**没有任何电池元素**；
11. **找到真实应答通道后仍未应答**：从元素表读到 `25A7` 的真实通道是
   feature `0x06`（7 字节）→ input `0x02`（7 字节），与 CompX 驱动的 `0x08/0x09`
   不同。按这条正确通道把命令 `0x00`~`0x0F` 逐条发送、每条等 1.5 秒，
   **16 条命令全部无应答**，`input 0x02` 零数据。

外部佐证：`ferloom/Wireless-Device-Battery-Monitor` issue #562、#137 记录同一
VID/PID 没有文档化的电量读法。

因此界面显示 **「未上报」**（底部状态栏注明"固件未提供电量数据"），不编造数值。
要支持它只能等厂商公开协议。**这类设备若改用有线或蓝牙连接**，只要描述符里带
标准电池用法，程序会自动读出来 —— 通用路径不必改代码。

**鼠标静置会休眠。** 接收器接受写入但不回包（读数为「休眠」，卡片变灰但保留上次
电量）。这是硬件行为，软件做不到「开着就能一直读」：

- 动一下鼠标的那一瞬间，扫描器会立刻补扫（输入活动监测），一般一两秒内就恢复显示；
- 操作期间按 1.5 秒间隔重扫，所以边用边看不会停在「休眠」；
- 用户离开后间隔退到 20 秒、正常节律 60 秒（可在设置里改），不会一直空转去打扰接收器。

## 目录

```
main.py                入口（--tray / --demo / --diag / --debug）
app/hid/core.py        macOS IOKit HID 后端（对外接口与 Windows 版一致）
app/hid/report_descriptor.py  报告描述符解析，把接口粒度还原成集合粒度
app/engine/protocols.py        各厂商协议帧与解析（按通道形状匹配，不锁 VID）
app/engine/scanner.py          枚举、分组、调度、休眠补扫
app/engine/models.py           数据模型与型号表
app/ui/                        主窗口、托盘、弹窗、主题
app/core/                      设置、自启、单实例、AppKit 辅助
app/resources/                 图标与产品图
tools/                         探测、截图与抠图脚本
```

工具（都不参与运行时）：

| 脚本 | 用途 |
|---|---|
| `tools/shot_macos.py` | 实机截图（真实读数，不 mock）；顺便验证扫描链路 |
| `tools/make_photo_icon.py` | 白底厂商图 → 抗锯齿透明 PNG |
| `tools/diag_scan.py` / `longrun_scan.py` | 枚举与长时间扫描日志 |
| `tools/probe_*.py` | 移植期的实证脚本，每条「已知限制」都对应一个可复现的脚本：`probe_compx.py`（Nordic 52 帧）、`probe_kb_full.py`（全表 feature 扫描与写回）、`probe_kb_answer.py`（17 字节 CompX 约定）、`probe_kb_delay.py`（延迟应答）、`probe_kb_output.py`（Output 报告）、`probe_kb_watch.py`（状态下变化取证）、`probe_kb_wireless.py`（`0x06`→`0x02` 全命令）、`probe_macos.py`、`probe_reports.py` 等 |
| `tools/test_scanner_guard.py` / `test_loop_live.py` / `test_single_instance.py` | 扫描守卫、循环存活、单实例互斥 |
