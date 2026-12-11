# 2.4G Battery Check · macOS

常驻菜单栏的 2.4G 无线外设电量监控。用 macOS 原生 IOKit 直接读 HID 报告，
不装厂商驱动、不猜数值；也支持按标准 HID 电量用法读取其它品牌的键鼠。

## 使用

本地构建（只需 PySide6 与 PyInstaller）：

```bash
pip3 install PySide6 pyinstaller
python3 -m PyInstaller --noconfirm 2.4G-Battery-Check.spec
```

产物在 `dist/2.4G Battery Check.app`。首次运行请在
「系统设置 → 隐私与安全性 → 输入监控」里勾选本应用；每次重新打包
（签名变化）后需要重新勾一次，这是 macOS 的机制。

## 致谢

本项目是 [InkRain/2.4G-Battery-Check](https://github.com/InkRain/2.4G-Battery-Check)
的 macOS 移植版。协议逆向与最初的实现全部来自原作者 **InkRain**，感谢开源。
协议资料另参考 Rainy75Desktop、mouse_tray、GearPower、HaloBattery、Solaar。

详细的逐版本改动与实机验证记录见 [DEVELOPMENT.md](DEVELOPMENT.md)。
