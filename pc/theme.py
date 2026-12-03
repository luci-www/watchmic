# -*- coding: utf-8 -*-
"""theme.py — 腕麦电脑端的统一视觉：一份配色 + 两套控件样式。

主窗口（receiver_app）和语音指令窗口（cmd_ui）都从这里取色，
改一处两边一起变。

配色思路
--------
原来整套界面是深底 + 浅字：底色 #0D141A、次要文字 #77839A，
在普通亮度的显示器上小字号几乎糊成一片。现在换成浅底深字：

  底    —— 很淡的薄荷白（#FCFEFD → #EDF6F1），不是刺眼的纯白，
            长时间看不累，也不像纯白那样把窗口边缘糊掉；
  正文  —— 近黑的墨绿灰 #1E2E29，和绿色强调同一个色相，看着不脏；
  次要  —— #677D76，比原来的 #77839A 亮两档，小字也读得清；
  强调  —— 绿色原样保留（#7FE3C0 / #3FAF8E），
            浅底上做文字时压深到 #0E7259 保证对比度，做底色时用 #E7F7F1。

一句话：绿色还是那个绿色，其余颜色从「暗」换成「淡」，只把该醒目的地方画深。
"""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QPalette

# ---------------------------------------------------------------- 颜色

BG_TOP = "#FCFEFD"        # 窗口底色（上）
BG_BOT = "#EDF6F1"        # 窗口底色（下，微青）
CARD = "#FFFFFF"          # 卡片
SOFT = "#F4FAF7"          # 卡片里的浅底（说明块等）
LINE = "#DEEAE4"          # 描边
LINE_SOFT = "#EAF2EE"     # 卡片内的分隔线

TEXT = "#1E2E29"          # 正文
TEXT_SUB = "#3C5049"      # 次正文（值、列表副标题）
MUTED = "#677D76"         # 说明文字
HINT = "#8B9E97"          # 最弱的一档（占位、单位）

ACCENT = "#3FAF8E"        # 主题绿（原样保留）
ACCENT_LIGHT = "#7FE3C0"  # 亮绿（原样保留，用于渐变起点/进度）
ACCENT_DEEP = "#2C8F76"   # 深绿（悬停）
ACCENT_TEXT = "#0E7259"   # 浅底上当文字用的绿（保证对比度）
ACCENT_SOFT = "#E7F7F1"   # 绿色浅底（选中、按钮底）
ACCENT_EDGE = "#BFE8DA"   # 绿色描边

REC = "#E2574B"           # 录音/出错
REC_TEXT = "#BF3F2C"      # 浅底上的红字
REC_SOFT = "#FDECEA"
WARN = "#C08A1C"          # 提醒
WARN_TEXT = "#9A6C0F"
INK = "#06302A"           # 绿底上的字

# 常用 QColor
C_BG_TOP = QColor(BG_TOP)
C_BG_BOT = QColor(BG_BOT)
C_CARD = QColor(CARD)
C_SOFT = QColor(SOFT)
C_LINE = QColor(LINE)
C_LINE_SOFT = QColor(LINE_SOFT)
C_TEXT = QColor(TEXT)
C_TEXT_SUB = QColor(TEXT_SUB)
C_MUTED = QColor(MUTED)
C_HINT = QColor(HINT)
C_ACCENT = QColor(ACCENT)
C_ACCENT_LIGHT = QColor(ACCENT_LIGHT)
C_ACCENT_DEEP = QColor(ACCENT_DEEP)
C_ACCENT_TEXT = QColor(ACCENT_TEXT)
C_ACCENT_SOFT = QColor(ACCENT_SOFT)
C_ACCENT_EDGE = QColor(ACCENT_EDGE)
C_REC = QColor(REC)
C_REC_TEXT = QColor(REC_TEXT)
C_WARN = QColor(WARN)
C_INK = QColor(INK)

UI_FONT = "Microsoft YaHei"
MONO_FONT = "Consolas"


def font(px: float, weight: QFont.Weight = QFont.Normal,
         family: str = UI_FONT) -> QFont:
    """按像素字号取字体。px 允许小数，取整后再设。"""
    f = QFont(family)
    f.setPixelSize(max(1, int(round(px))))
    if weight != QFont.Normal:
        f.setWeight(weight)
    return f


# ---------------------------------------------------------------- 主窗控件

# __ARROW__ 由调用方替换成下拉箭头图片的绝对路径（QSS 画不出三角形）
QSS_APP = """
QComboBox {
    background: #FFFFFF; border: 1px solid #DEEAE4; border-radius: 10px;
    padding: 0 12px; color: #1E2E29; font-size: 13px;
}
QComboBox:hover { border-color: #BFE8DA; }
QComboBox:focus { border-color: #3FAF8E; }
QComboBox::drop-down { border: none; width: 28px; }
QComboBox::down-arrow { image: url("__ARROW__"); width: 13px; height: 13px; }
QComboBox QAbstractItemView {
    background: #FFFFFF; border: 1px solid #DEEAE4; border-radius: 10px;
    color: #1E2E29; selection-background-color: #E7F7F1;
    selection-color: #0E7259; outline: none; padding: 6px;
}
QSlider::groove:horizontal {
    height: 6px; background: #E1EDE7; border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                stop:0 #7FE3C0, stop:1 #3FAF8E);
    border-radius: 3px;
}
QSlider::handle:horizontal {
    width: 18px; height: 18px; margin: -6px 0; border-radius: 9px;
    background: #FFFFFF; border: 2px solid #3FAF8E;
}
QSlider::handle:horizontal:hover { border-color: #2C8F76; background: #F3FCF8; }
QMenu {
    background: #FFFFFF; border: 1px solid #DEEAE4; border-radius: 10px;
    padding: 7px; color: #1E2E29; font-size: 13px;
}
QMenu::item { padding: 8px 26px 8px 16px; border-radius: 7px; }
QMenu::item:selected { background: #E7F7F1; color: #0E7259; }
QMenu::separator { height: 1px; background: #EAF2EE; margin: 6px 10px; }
QToolTip {
    background: #FFFFFF; color: #1E2E29; border: 1px solid #DEEAE4;
    padding: 5px 8px; border-radius: 6px;
}
QMessageBox { background: #FFFFFF; }
QMessageBox QLabel { color: #1E2E29; }
QMessageBox QPushButton {
    background: #F4FAF7; border: 1px solid #DEEAE4; border-radius: 8px;
    padding: 6px 18px; color: #1E2E29; min-width: 64px;
}
QMessageBox QPushButton:hover { border-color: #BFE8DA; background: #E7F7F1; }
"""


# ---------------------------------------------------------------- 指令窗

QSS_CMD = """
QWidget { color: #1E2E29; font-family: "Microsoft YaHei"; font-size: 13px; }
QLabel#title { font-size: 20px; font-weight: 600; color: #1E2E29; }
QLabel#sub { font-size: 12px; color: #677D76; }
QLabel#field { font-size: 12px; color: #4E665F; }
QLabel#tip { font-size: 12px; color: #7A8C85; }
QLabel#status { font-size: 12px; color: #677D76; }
QLineEdit, QPlainTextEdit {
    background: #FFFFFF; border: 1px solid #DEEAE4; border-radius: 10px;
    padding: 9px 12px; color: #1E2E29; font-size: 13px;
    selection-background-color: #CFEFE3; selection-color: #0E7259;
}
QLineEdit:hover, QPlainTextEdit:hover { border-color: #BFE8DA; }
QLineEdit:focus, QPlainTextEdit:focus { border-color: #3FAF8E; }
QLineEdit:disabled, QPlainTextEdit:disabled {
    background: #F7FBFA; color: #A2B3AD; border-color: #EAF2EE;
}
QComboBox {
    background: #FFFFFF; border: 1px solid #DEEAE4; border-radius: 10px;
    padding: 8px 12px; color: #1E2E29; font-size: 13px;
}
QComboBox:hover { border-color: #BFE8DA; }
QComboBox:focus { border-color: #3FAF8E; }
QComboBox::drop-down { border: none; width: 28px; }
QComboBox::down-arrow { image: url("__ARROW__"); width: 13px; height: 13px; }
QComboBox QAbstractItemView {
    background: #FFFFFF; border: 1px solid #DEEAE4; border-radius: 10px;
    color: #1E2E29; selection-background-color: #E7F7F1;
    selection-color: #0E7259; outline: none; padding: 6px;
}
QListWidget {
    background: #FFFFFF; border: 1px solid #DEEAE4; border-radius: 14px;
    outline: none; padding: 6px;
}
QPushButton {
    background: #F6FBF9; border: 1px solid #DEEAE4; border-radius: 10px;
    padding: 9px 16px; color: #1E2E29; font-size: 13px;
}
QPushButton:hover { border-color: #BFE8DA; background: #EFF9F5; }
QPushButton:pressed { background: #E7F7F1; }
QPushButton:disabled { color: #A6B6B0; background: #F7FBFA; }
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 #7FE3C0, stop:1 #3FAF8E);
    border: none; color: #06302A; font-weight: 600; padding: 10px 24px;
}
QPushButton#primary:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 #9BEED3, stop:1 #46BC98);
}
QPushButton#ghost {
    background: transparent; border: 1px solid #DEEAE4; color: #4E665F;
    padding: 9px 10px;
}
QPushButton#ghost:hover { border-color: #BFE8DA; color: #0E7259; background: #F4FBF8; }
QPushButton#xbtn {
    background: transparent; border: none; border-radius: 16px;
    color: #677D76; padding: 0;
}
QPushButton#xbtn:hover { background: #FDECEA; color: #BF3F2C; }
QWidget#card {
    background: #F4FAF7; border: 1px solid #E3EEE9; border-radius: 14px;
}
QLabel#cardTitle { font-size: 12px; color: #4E665F; font-weight: 600; }
QLabel#cardBody { font-size: 12px; color: #677D76; }
QScrollBar:vertical { background: transparent; width: 9px; margin: 3px; }
QScrollBar::handle:vertical {
    background: #CFE0D9; border-radius: 5px; min-height: 28px;
}
QScrollBar::handle:vertical:hover { background: #A9C6BC; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QMessageBox { background: #FFFFFF; }
QMessageBox QLabel { color: #1E2E29; font-size: 13px; }
QMessageBox QPushButton {
    background: #F4FAF7; border: 1px solid #DEEAE4; border-radius: 8px;
    padding: 7px 20px; color: #1E2E29; min-width: 68px;
}
QMessageBox QPushButton:hover { border-color: #BFE8DA; background: #E7F7F1; }
"""


def palette() -> QPalette:
    """浅色调色板。给 Fusion 风格兜底，免得原生控件仍是深色。"""
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(BG_TOP))
    pal.setColor(QPalette.WindowText, QColor(TEXT))
    pal.setColor(QPalette.Base, QColor(CARD))
    pal.setColor(QPalette.AlternateBase, QColor(SOFT))
    pal.setColor(QPalette.Text, QColor(TEXT))
    pal.setColor(QPalette.Button, QColor(SOFT))
    pal.setColor(QPalette.ButtonText, QColor(TEXT))
    pal.setColor(QPalette.Highlight, QColor(ACCENT))
    pal.setColor(QPalette.HighlightedText, QColor(INK))
    pal.setColor(QPalette.ToolTipBase, QColor(CARD))
    pal.setColor(QPalette.ToolTipText, QColor(TEXT))
    pal.setColor(QPalette.PlaceholderText, QColor(HINT))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor("#A6B6B0"))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#A6B6B0"))
    return pal
