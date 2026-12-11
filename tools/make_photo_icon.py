"""把厂商产品图（webp/jpg/png）的白底抠成透明 PNG，供设备卡片显示。

不依赖 PIL / numpy —— 只用 PySide6 的 QImage，避免为一张图标引入第三方包。

关键点：**在高分辨率上算遮罩，再把遮罩平滑缩放成 alpha**。
如果直接在显示尺寸上把背景 alpha 硬切成 0，边缘会是一圈台阶状锯齿；先出
800px 的 0/255 遮罩、再用 SmoothTransformation 缩到 320px，缩放时会对遮罩
做面积平均，天然得到抗锯齿的过渡边。

用法:
    python tools/make_photo_icon.py <输入图> <输出文件名>
"""
import os
import sys
from collections import deque

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QImageReader

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RES = os.path.join(ROOT, "app", "resources")

WORK_EDGE = 800       # 算遮罩的分辨率（越大边缘越准，也越慢）
OUT_EDGE = 320        # 最终输出长边（卡片最大只画到 116×84）
NEAR_WHITE = 250      # r/g/b 全部 >= 该值才算"背景白"
                      # 不能放松到 242：银白机身的侧键高光也接近白色，门槛一松
                      # 洪水填充会顺着高光啃进机身，抠出个缺口
PEEL_LUM = 198        # 贴着背景、亮度 >= 该值且几乎无彩色的像素是白环/投影
PEEL_SAT = 16
PEEL_PASSES = 1
PAD = 6               # 裁剪后留白（按输出尺寸计）


def load(path: str, edge: int) -> QImage:
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    im = reader.read()
    if im.isNull():
        raise SystemExit(f"读不出图片: {path} ({reader.errorString()})")
    im = im.convertToFormat(QImage.Format_ARGB32)
    if max(im.width(), im.height()) > edge:
        im = im.scaled(edge, edge, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return im


def background_mask(im: QImage) -> bytearray:
    """返回逐像素遮罩：1=背景（透明），0=产品。"""
    w, h = im.width(), im.height()
    buf = im.bits()                      # ARGB32 在内存里是小端 BGRA
    rb = im.bytesPerLine()

    def idx(x, y):
        return y * rb + x * 4

    def is_white(x, y):
        i = idx(x, y)
        return (buf[i] >= NEAR_WHITE and buf[i + 1] >= NEAR_WHITE
                and buf[i + 2] >= NEAR_WHITE)

    mask = bytearray(w * h)
    dq = deque()

    def push(x, y):
        if 0 <= x < w and 0 <= y < h:
            k = y * w + x
            if not mask[k] and is_white(x, y):
                mask[k] = 1
                dq.append((x, y))

    for x in range(w):
        push(x, 0)
        push(x, h - 1)
    for y in range(h):
        push(0, y)
        push(w - 1, y)
    while dq:
        x, y = dq.popleft()
        push(x - 1, y)
        push(x + 1, y)
        push(x, y - 1)
        push(x, y + 1)

    # 再从外向内剥掉几圈「贴着背景、很亮且几乎无彩色」的像素：
    # 厂商图产品边缘有一圈抗锯齿白环，底下还有一层浅灰投影，两者都是
    # 「亮 + 无彩」；深色轮廓线亮度低，会被保留。
    for _ in range(PEEL_PASSES):
        kill = []
        for y in range(h):
            for x in range(w):
                k = y * w + x
                if mask[k]:
                    continue
                edge = ((x > 0 and mask[k - 1]) or (x + 1 < w and mask[k + 1])
                        or (y > 0 and mask[k - w]) or (y + 1 < h and mask[k + w]))
                if not edge:
                    continue
                i = idx(x, y)
                r, g, b = buf[i], buf[i + 1], buf[i + 2]
                if (r + g + b) / 3 >= PEEL_LUM and max(r, g, b) - min(r, g, b) <= PEEL_SAT:
                    kill.append(k)
        for k in kill:
            mask[k] = 1
    return mask


def mask_to_gray(mask: bytearray, w: int, h: int) -> QImage:
    """0/255 灰度图：背景黑、产品白。交给平滑缩放去做抗锯齿。"""
    out = QImage(w, h, QImage.Format_Grayscale8)
    out.fill(0)
    buf = out.bits()
    rb = out.bytesPerLine()
    for y in range(h):
        row = y * w
        base = y * rb
        for x in range(w):
            if not mask[row + x]:
                buf[base + x] = 255
    return out


def apply_alpha(rgb: QImage, alpha: QImage) -> QImage:
    """把灰度图当 alpha 通道写进 ARGB32 图（逐像素，尺寸很小）。"""
    w, h = rgb.width(), rgb.height()
    out = rgb.copy().convertToFormat(QImage.Format_ARGB32)
    buf = out.bits()
    rb = out.bytesPerLine()
    abuf = alpha.bits()
    arb = alpha.bytesPerLine()
    for y in range(h):
        base = y * rb
        abase = y * arb
        for x in range(w):
            buf[base + x * 4 + 3] = abuf[abase + x]
    return out


def trim(im: QImage) -> QImage:
    """裁掉四周全透明的边，留 PAD 像素白边。"""
    w, h = im.width(), im.height()
    buf = im.bits()
    rb = im.bytesPerLine()
    x0, y0, x1, y1 = w, h, -1, -1
    for y in range(h):
        base = y * rb
        for x in range(w):
            if buf[base + x * 4 + 3] > 8:
                if x < x0:
                    x0 = x
                if x > x1:
                    x1 = x
                if y < y0:
                    y0 = y
                y1 = y
    if x1 < 0:
        return im
    x0 = max(0, x0 - PAD)
    y0 = max(0, y0 - PAD)
    x1 = min(w - 1, x1 + PAD)
    y1 = min(h - 1, y1 + PAD)
    return im.copy(x0, y0, x1 - x0 + 1, y1 - y0 + 1)


def main(argv) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    src, name = argv[1], argv[2]
    if not name.lower().endswith(".png"):
        name += ".png"
    os.makedirs(RES, exist_ok=True)

    work = load(src, WORK_EDGE)
    mask = background_mask(work)
    gray = mask_to_gray(mask, work.width(), work.height())

    # 颜色与遮罩各自平滑缩放，再合成 —— 边缘过渡由缩放时的面积平均产生
    scale = OUT_EDGE / max(work.width(), work.height())
    out_w = max(1, round(work.width() * scale))
    out_h = max(1, round(work.height() * scale))
    rgb_small = work.convertToFormat(QImage.Format_RGB32).scaled(
        out_w, out_h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    alpha_small = gray.scaled(out_w, out_h, Qt.IgnoreAspectRatio,
                              Qt.SmoothTransformation)
    out = trim(apply_alpha(rgb_small, alpha_small))

    dst = os.path.join(RES, name)
    if not out.save(dst, "PNG"):
        raise SystemExit(f"写不出: {dst}")
    print(f"{name}: {out.width()}x{out.height()} 透明 PNG -> {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
