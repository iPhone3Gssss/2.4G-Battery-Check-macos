"""核心工具包：设置、授权、开机自启、单实例、原生窗口与玻璃材质。

这里刻意不做 re-export。全仓的导入都写明子模块（``from app.core.settings
import AppSettings``），包级转发没有调用方；反而会在 import 包时连带加载用不到
的模块（例如 ``app.engine.__init__`` 曾经一 import models 就加载整套协议栈）。
"""
