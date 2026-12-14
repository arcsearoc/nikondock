#!/usr/bin/env python3
"""生成 NikonDock 图标：深蓝渐变底 + 相机机身 + 黄色快门 + 下载箭头。

输出:
  nikondock/ICON.PNG (64x64), ICON_256.PNG (256x256)
  nikondock/app/ui/images/icon_64.png, icon_256.png
"""
import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def make(size: int) -> bytes:
    """返回 RGBA 像素。"""
    px = bytearray(size * size * 4)

    # 圆角矩形遮罩
    radius = size * 0.22

    def in_rounded(x, y):
        if radius <= x < size - radius or radius <= y < size - radius:
            return True
        cx = radius if x < size / 2 else size - radius
        cy = radius if y < size / 2 else size - radius
        return (x - cx) ** 2 + (y - cy) ** 2 <= radius * radius

    # 背景：对角渐变 深蓝 -> 紫
    c1 = (30, 58, 138)   # blue-900
    c2 = (88, 28, 135)   # purple-800

    def sd_seg(px_, py_, ax, ay, bx, by):
        """点到线段距离"""
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        t = 0 if l2 == 0 else max(0, min(1, ((px_ - ax) * dx + (py_ - ay) * dy) / l2))
        ex, ey = ax + t * dx, ay + t * dy
        return ((px_ - ex) ** 2 + (py_ - ey) ** 2) ** 0.5

    for y in range(size):
        for x in range(size):
            if not in_rounded(x + 0.5, y + 0.5):
                continue
            t = (x + y) / (2 * size)
            r, g, b = lerp(c1, c2, t)

            s = size
            fx, fy = x / s, y / s  # 归一化坐标

            # --- 相机机身 (圆角矩形 0.14-0.86 x 0.30-0.78) ---
            body_x0, body_x1, body_y0, body_y1 = 0.14, 0.86, 0.30, 0.78
            br = 0.06
            bx0, bx1 = body_x0 * s + br * s, body_x1 * s - br * s
            by0, by1 = body_y0 * s + br * s, body_y1 * s - br * s
            d = sd_seg(x, y, bx0, by0, bx1, by0)
            d = min(d, sd_seg(x, y, bx0, by1, bx1, by1))
            d = min(d, sd_seg(x, y, bx0, by0, bx0, by1))
            d = min(d, sd_seg(x, y, bx1, by0, bx1, by1))
            in_body_x = body_x0 * s <= x <= body_x1 * s
            in_body_y = body_y0 * s <= y <= body_y1 * s
            corner = (x - (body_x0 * s + br * s if x < s / 2 else body_x1 * s - br * s)) ** 2 + \
                     (y - (body_y0 * s + br * s if y < s / 2 else body_y1 * s - br * s)) ** 2
            in_body = (in_body_x and in_body_y) or (in_body_x and corner <= (br * s) ** 2) \
                or (in_body_y and corner <= (br * s) ** 2) or \
                (x >= body_x0 * s + br * s and y >= body_y0 * s + br * s and
                 x <= body_x1 * s - br * s and y <= body_y1 * s - br * s)

            # --- 取景器凸起 (0.30-0.44 x 0.22-0.30) ---
            in_view = (0.30 * s <= x <= 0.44 * s) and (0.22 * s <= y <= 0.30 * s)

            # --- 镜头 (圆心 0.5,0.54 半径 0.16) ---
            lcx, lcy, lr = 0.5 * s, 0.54 * s, 0.16 * s
            ldist = ((x - lcx) ** 2 + (y - lcy) ** 2) ** 0.5

            # --- 快门按钮 (0.72,0.26 半径 0.035) 黄色 ---
            scx, scy, sr = 0.74 * s, 0.27 * s, 0.045 * s
            sdist = ((x - scx) ** 2 + (y - scy) ** 2) ** 0.5

            # --- 下载箭头 (机身下方 0.5, 0.80-0.92) 白色 ---
            arrow_cx = 0.5 * s
            in_arrow = (abs(x - arrow_cx) <= 0.035 * s) and (0.62 * s <= y <= 0.80 * s)
            # 箭头头部三角
            head = (y >= 0.78 * s) and (y <= 0.90 * s) and \
                   (abs(x - arrow_cx) <= (0.90 * s - y) * 0.55)

            white = (255, 255, 255)
            yellow = (250, 204, 21)
            dark = lerp(c1, (15, 23, 42), 0.55)

            if sdist <= sr:  # 快门按钮(黄)
                r, g, b = yellow
            elif ldist <= lr * 0.45:  # 镜头中心(白)
                r, g, b = white
            elif ldist <= lr:  # 镜头环
                r, g, b = dark
            elif in_body or in_view:
                r, g, b = white
            elif in_arrow or head:
                r, g, b = white
            i = (y * size + x) * 4
            px[i] = r
            px[i + 1] = g
            px[i + 2] = b
            px[i + 3] = 255

    return bytes(px)


def write_png(path: Path, size: int, rgba: bytes) -> None:
    def chunk(tag: bytes, data: bytes) -> bytes:
        c = tag + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c))

    raw = bytearray()
    for y in range(size):
        raw.append(0)  # filter none
        raw.extend(rgba[y * size * 4:(y + 1) * size * 4])
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)
    print(f"wrote {path} ({size}x{size}, {len(png)} bytes)")


def main():
    for size, targets in [
        (64, ["nikondock/ICON.PNG", "nikondock/app/ui/images/icon_64.png"]),
        (256, ["nikondock/ICON_256.PNG", "nikondock/app/ui/images/icon_256.png"]),
    ]:
        rgba = make(size)
        for t in targets:
            write_png(ROOT / t, size, rgba)


if __name__ == "__main__":
    main()