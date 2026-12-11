"""引擎包：数据模型、各厂商电量协议、后台扫描调度。

不做 re-export：各模块之间直接按需导入。包级转发会带来一个副作用 —— 只要
``import app.engine.models``，整条协议栈（含 IOKit/CoreGraphics 的 CDLL）
就被一起加载，启动和测试都变慢。
"""
