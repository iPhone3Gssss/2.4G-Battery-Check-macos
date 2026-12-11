"""HID 报告描述符解析：把 macOS 的接口粒度还原成 Windows 的集合粒度。

Windows 把每个顶层 collection 暴露成一个独立的设备接口路径（`&col02`），
macOS 则一个 USB 接口一个 IOHIDDevice，接口内所有顶层 collection 共用一个句柄，
`PrimaryUsagePage` 只反映第一个集合。本项目的协议匹配是按「集合的 usage page/usage
＋该集合的报告长度」来的，为了不改协议层、也不放宽判据，这里按描述符逐项解析，
还原出与 Windows 语义一致的集合视图：

- 每个顶层 collection 一个 `HidCollection`
- 报告长度按该集合内所有主项（Input/Output/Feature）累加，嵌套集合并入父集合
- 集合内出现 Report ID 时，长度补 1 字节（Windows 的 *ReportByteLength 含 ID）
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Set, Tuple

_MAIN_INPUT = 0x8
_MAIN_OUTPUT = 0x9
_MAIN_FEATURE = 0xB
_MAIN_COLLECTION = 0xA
_MAIN_END_COLLECTION = 0xC

_GLOBAL_USAGE_PAGE = 0x0
_GLOBAL_REPORT_SIZE = 0x7
_GLOBAL_REPORT_ID = 0x8
_GLOBAL_REPORT_COUNT = 0x9


@dataclass
class HidCollection:
    """描述符里的一个顶层 collection。"""
    usage_page: int
    usage: int
    # {(report_id, type): 该报告累计的负载字节数}，type 为 "in"/"out"/"feat"
    sizes: Dict[Tuple[int, str], int] = field(default_factory=dict)
    report_ids: Set[int] = field(default_factory=set)

    def length(self, kind: str) -> int:
        """该集合某类报告的最大字节数（含 1 字节 report ID）。"""
        payload = max((v for (rid, k), v in self.sizes.items() if k == kind), default=0)
        if payload == 0:
            return 0
        numbered = any(rid for (rid, k) in self.sizes if k == kind)
        return payload + (1 if numbered else 0)


def parse_collections(descriptor: bytes) -> List[HidCollection]:
    """解析报告描述符，返回顶层 collection 列表（按描述符顺序）。"""
    collections: List[HidCollection] = []
    stack: List[HidCollection] = []

    usage_page = 0
    report_size = 0
    report_count = 0
    report_id = 0
    usage = 0

    i = 0
    n = len(descriptor)
    while i < n:
        prefix = descriptor[i]
        i += 1
        if prefix == 0xFE:                     # 长项：跳过
            if i >= n:
                break
            size = descriptor[i]
            i += 1 + size
            continue

        item_size = prefix & 0x03
        item_type = (prefix >> 2) & 0x03
        item_tag = prefix >> 4
        width = (0, 1, 2, 4)[item_size]
        if i + width > n:
            break
        value = int.from_bytes(descriptor[i:i + width], "little") if width else 0
        i += width

        if item_type == 0x1:                   # 全局项
            if item_tag == _GLOBAL_USAGE_PAGE:
                usage_page = value & 0xFFFF
            elif item_tag == _GLOBAL_REPORT_SIZE:
                report_size = value
            elif item_tag == _GLOBAL_REPORT_COUNT:
                report_count = value
            elif item_tag == _GLOBAL_REPORT_ID:
                report_id = value
            continue

        if item_type == 0x2:                   # 局部项
            if item_tag == 0x0:                # Usage
                usage = value & 0xFFFF
            continue

        if item_type != 0x0:                   # 保留项
            continue

        if item_tag == _MAIN_COLLECTION:
            # Collection 项的数据是「集合类型」（Application/Physical/Logical），
            # 集合自身的 usage 来自紧邻它之前的 Usage 项；只有 4 字节写法的
            # Collection 才直接携带扩展 usage（page 在高 16 位）。
            if width == 4:
                page, coll_usage = (value >> 16) & 0xFFFF, value & 0xFFFF
            else:
                page, coll_usage = usage_page, usage
            coll = HidCollection(usage_page=page, usage=coll_usage)
            if not stack:                  # 只把顶层 collection 收进结果
                collections.append(coll)
            stack.append(coll)
            usage = 0
            continue

        if item_tag == _MAIN_END_COLLECTION:
            if stack:
                child = stack.pop()
                if stack:                      # 嵌套集合并入父集合的报告长度
                    parent = stack[-1]
                    for key, size in child.sizes.items():
                        parent.sizes[key] = parent.sizes.get(key, 0) + size
                    parent.report_ids |= child.report_ids
            usage = 0
            continue

        if item_tag in (_MAIN_INPUT, _MAIN_OUTPUT, _MAIN_FEATURE) and stack:
            kind = {_MAIN_INPUT: "in", _MAIN_OUTPUT: "out", _MAIN_FEATURE: "feat"}[item_tag]
            nbytes = (report_size * report_count + 7) // 8
            key = (report_id, kind)
            coll = stack[-1]
            coll.sizes[key] = coll.sizes.get(key, 0) + nbytes
            coll.report_ids.add(report_id)
            usage = 0

    return collections
