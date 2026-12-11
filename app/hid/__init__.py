"""HID 包：macOS 原生 IOKit 封装与报告描述符解析。

不做 re-export：对外的 ``HidDevice`` / ``HidInterfaceInfo`` / ``has_battery_usage``
等一律从 ``app.hid.core`` 显式导入，避免包初始化时把 ctypes 框架一起拉起。
"""
