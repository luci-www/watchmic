#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成手表桌面图标（方案 A：青底 + 深色实心麦克风）。

为什么不用现成的 app_256.png：那张是给 Windows 用的 256px 线条图，
缩到手表桌面的 68px 时，3px 的托架弧线糊成一团，只剩胶囊和一条竖线，
看起来就是个字母 i。这里按 100×100 的几何重画，所有笔画按比例缩放，
48px 下托架仍有 3.8px 宽，形状不散。

输出：
  res/mipmap-{mdpi,hdpi,xhdpi,xxhdpi,xxxhdpi}/ic_launcher.png   （老系统兜底）
  design/icon_512.png                                           （预览用）

自适应图标（API 26+，手表上是 API 30，实际走这一套）是手写的矢量：
  res/drawable/ic_launcher_foreground.xml
  res/values/colors.xml
  res/mipmap-anydpi-v26/ic_launcher.xml
两套必须一起改，改形状先改本文件再同步 foreground.xml。

用法：python make_icon.py
"""
import os
import sys

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath, QPen

MINT = "#7FE3C0"        # 主题绿，和 PadView 里按钮的浅色端一致
INK = "#0B1F1A"         # 近黑墨绿，比纯黑柔和

# 100×100 设计稿里的几何。这组数字试过 4 版：
# 胶囊再宽、托架再粗就变成「奖杯」；去掉底座横条就变成「棒棒糖」。
# 现在的比例在 68px（手表桌面实际大小）下托架仍是一条完整的碗，不像字母 i。
CAP_W, CAP_H, CAP_TOP = 22.0, 36.0, 19.0
CRADLE_R, CRADLE_CY, CRADLE_W = 19.0, 48.0, 6.5
STEM_W, STEM_BOT = 7.0, 79.0
BASE_W, BASE_H = 22.0, 6.0

DENSITIES = [("mdpi", 48), ("hdpi", 72), ("xhdpi", 96),
             ("xxhdpi", 144), ("xxxhdpi", 192)]

HERE = os.path.dirname(os.path.abspath(__file__))


def draw_glyph(p: QPainter) -> None:
    """只画麦克风本体，坐标仍在 100×100 设计稿里，由调用方负责缩放。"""
    p.setPen(Qt.NoPen)
    cx = 50.0
    p.setBrush(QColor(INK))
    p.drawRoundedRect(QRectF(cx - CAP_W / 2, CAP_TOP, CAP_W, CAP_H),
                      CAP_W / 2, CAP_W / 2)

    # 托架：从 180° 扫 180° 到 360°，在 Qt 里正好是下半圆（经过 6 点钟）
    cradle = QPainterPath()
    cradle.arcMoveTo(QRectF(cx - CRADLE_R, CRADLE_CY - CRADLE_R, CRADLE_R * 2, CRADLE_R * 2), 180)
    cradle.arcTo(QRectF(cx - CRADLE_R, CRADLE_CY - CRADLE_R, CRADLE_R * 2, CRADLE_R * 2), 180, 180)
    pen = QPen(QColor(INK), CRADLE_W)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawPath(cradle)
    p.setPen(Qt.NoPen)

    # 支杆从托架弧的最低点往外长，别留缝（弧外缘 = CY + R + W/2）
    stem_top = CRADLE_CY + CRADLE_R - CRADLE_W / 2
    p.setBrush(QColor(INK))
    p.drawRect(QRectF(cx - STEM_W / 2, stem_top, STEM_W, STEM_BOT - stem_top))
    p.drawRoundedRect(QRectF(cx - BASE_W / 2, STEM_BOT, BASE_W, BASE_H),
                      BASE_H / 2, BASE_H / 2)


def draw(p: QPainter, size: float) -> None:
    """老系统用的整圆形图标：底色圆 + 麦克风。"""
    p.scale(size / 100.0, size / 100.0)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(MINT))
    p.drawEllipse(QRectF(0, 0, 100, 100))
    draw_glyph(p)


def render(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    try:
        draw(p, float(size))
    finally:
        p.end()
    return img


# ---- 下面这套数字必须和 res/drawable/ic_launcher_foreground.xml 的 group 一致 ----
ADAPTIVE_SCALE = 0.82
ADAPTIVE_TX = 13.0
ADAPTIVE_TY = 11.36


def render_adaptive(size: int) -> QImage:
    """按自适应图标的规则合成：108 视口、满铺底色、前景按 0.82 缩进安全区。"""
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    try:
        # 启动器会按自己的形状裁切，这里按圆形裁一刀，模拟桌面上的样子
        p.setClipPath(_circle(QRectF(0, 0, size, size)))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(MINT))
        p.drawRect(QRectF(0, 0, size, size))
        p.scale(size / 108.0, size / 108.0)
        p.translate(ADAPTIVE_TX, ADAPTIVE_TY)
        p.scale(ADAPTIVE_SCALE, ADAPTIVE_SCALE)
        draw_glyph(p)
    finally:
        p.end()
    return img


def _circle(rect: QRectF) -> QPainterPath:
    path = QPainterPath()
    path.addEllipse(rect)
    return path


def main() -> int:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])

    for name, px in DENSITIES:
        d = os.path.join(HERE, "res", f"mipmap-{name}")
        os.makedirs(d, exist_ok=True)
        out = os.path.join(d, "ic_launcher.png")
        if not render(px).save(out, "PNG"):
            print(f"!! 写不出 {out}")
            return 1
        print(f"  {out}  {px}x{px}")

    d = os.path.join(HERE, "design")
    os.makedirs(d, exist_ok=True)
    out = os.path.join(d, "icon_512.png")
    render(512).save(out, "PNG")
    print(f"  {out}  512x512")

    # 48px 是手表桌面真正显示的大小，单独存一张放大 6 倍的对比图，
    # 肉眼判断「会不会糊成字母」看这个，不要看 512 的那张。
    small = render(68).scaled(408, 408, Qt.KeepAspectRatio, Qt.FastTransformation)
    out = os.path.join(d, "icon_68_zoom.png")
    small.save(out, "PNG")
    print(f"  {out}  68px 最近邻放大（看小尺寸真实观感）")

    # 自适应图标（API 26+，手表实际走这套）的合成结果，用于核对前景有没有偏
    for px, name in ((96, "icon_adaptive_96.png"), (68, "icon_adaptive_68.png")):
        out = os.path.join(d, name)
        render_adaptive(px).scaled(px * 5, px * 5, Qt.KeepAspectRatio,
                                   Qt.FastTransformation).save(out, "PNG")
        print(f"  {out}  {px}px 自适应合成（放大 5 倍）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
