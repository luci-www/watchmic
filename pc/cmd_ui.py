# -*- coding: utf-8 -*-
"""cmd_ui.py — 语音指令管理窗口。

为什么要有这个窗口：指令表（commands.json）不该靠改文件、也不该靠程序预先猜。
用户自己知道「我装了哪个软件、放在哪、我想怎么喊它」，所以给他一个界面：

    左：所有指令            右：这一条怎么喊、要干什么
    底部：[新建] [删除]      [测试一下] [保存]

一条指令 = 名字 + 说法（说「腕麦 + 说法」触发）+ 动作。
动作支持五类：
    app     打开本机软件（选 exe 路径，或只填程序名）
    open    打开网址 / 文件夹 / 协议（https://… / C:\\某目录 / ms-settings:）
    run     运行命令行（notepad.exe、explorer.exe …）
    hotkey  按键快捷键（ctrl+shift+s、win+d、alt+tab）
    media   媒体键（播放暂停 / 上一首 / 下一首 / 静音 / 音量加减）

编辑的东西随时写回内存，切换条目不会丢；点「保存」或关窗时才落盘，然后通知
主程序 reload，立刻生效（不用重启腕麦）。
"""

from __future__ import annotations

import json
import os
import time

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QPushButton, QStackedWidget,
                               QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

import theme

# 窗口尺寸：900×620 → 980×700。全部靠布局排，放大后不会挤在一起
WIN_W, WIN_H = 980, 700

C_BG_TOP = theme.C_BG_TOP
C_BG_BOT = theme.C_BG_BOT
C_TEXT = theme.C_TEXT
C_TEXT_SUB = theme.C_TEXT_SUB
C_MUTED = theme.C_MUTED
C_ACCENT = theme.C_ACCENT
C_ACCENT_DEEP = theme.C_ACCENT_DEEP
C_ACCENT_LIGHT = theme.C_ACCENT_LIGHT
C_ACCENT_TEXT = theme.C_ACCENT_TEXT
C_ACCENT_SOFT = theme.C_ACCENT_SOFT
C_ACCENT_EDGE = theme.C_ACCENT_EDGE
C_INK = theme.C_INK
C_LINE = theme.C_LINE

# 动作类型。顺序就是下拉框顺序，第一个是新建时的默认值。
KINDS = [
    ("app", "打开本机软件"),
    ("open", "打开网址 / 文件夹 / 协议"),
    ("run", "运行命令（notepad.exe 之类）"),
    ("hotkey", "按键快捷键（ctrl+s 之类）"),
    ("media", "媒体键"),
]

MEDIA = [
    ("play_pause", "播放 / 暂停"),
    ("next", "下一首"),
    ("previous", "上一首"),
    ("mute", "静音"),
    ("volume_up", "音量加"),
    ("volume_down", "音量减"),
]

_KIND_LABEL = dict(KINDS)
_MEDIA_LABEL = dict(MEDIA)

_TIP = {
    "app": "选 exe 的完整路径最稳；也可以只填程序名（如 wechat），交给系统去找。",
    "open": "网址写 https://…；文件夹写 C:\\某个目录；系统页面写 ms-settings:",
    "run": "交给系统按命令行启动，例如 notepad.exe、explorer.exe",
    "hotkey": "写组合键，例如 ctrl+shift+s、win+d、alt+tab",
    "media": "选一个媒体键，说这句话就按下它。",
}


def describe(do: dict) -> str:
    """一句话说清这条指令要干嘛，给列表当副标题用。"""
    kind = (do or {}).get("type", "")
    target = (do or {}).get("target", "") or ""
    if kind == "app":
        base = os.path.basename(target) if ("\\" in target or "/" in target) else target
        return f"打开软件 · {base}" if base else "打开软件 · （还没选）"
    if kind == "open":
        return f"打开 · {target}"
    if kind == "run":
        return f"运行 · {target}"
    if kind == "hotkey":
        return f"快捷键 · {target}"
    if kind == "media":
        return f"媒体键 · {_MEDIA_LABEL.get(target, target)}"
    return kind or "（空）"


class CmdStore:
    """commands.json 的读写。保留文件里别的字段（wake / version），只改 commands。"""

    def __init__(self, path: str):
        self.path = path
        self.data = {}
        self.items = []
        self.load()

    def load(self):
        data = {}
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f) or {}
            except Exception:
                data = {}
        self.data = data
        self.items = list(data.get("commands") or [])

    def save(self):
        self.data["commands"] = self.items
        self.data.setdefault("version", 2)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)


class _TitleBar(QWidget):
    """无边框窗口的拖动条。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(46)
        self._off = None

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._off = e.globalPosition().toPoint() - self.window().frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._off is not None and e.buttons() & Qt.LeftButton:
            self.window().move(e.globalPosition().toPoint() - self._off)

    def mouseReleaseEvent(self, e):
        self._off = None


class _CmdDelegate(QStyledItemDelegate):
    """列表里一行两行字：名字 + 这条件令干什么。"""

    def sizeHint(self, opt, idx) -> QSize:
        return QSize(opt.rect.width(), 62)

    def paint(self, p: QPainter, opt, idx):
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        selected = bool(opt.state & QStyle.State_Selected)
        hover = bool(opt.state & QStyle.State_MouseOver)
        r = QRectF(opt.rect).adjusted(2, 2, -2, -2)

        if selected:
            p.setPen(QPen(C_ACCENT_EDGE, 1))
            p.setBrush(C_ACCENT_SOFT)
        elif hover:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.SOFT))
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(Qt.NoBrush)
        if selected or hover:
            p.drawRoundedRect(r, 11, 11)

        name = str(idx.data(Qt.DisplayRole) or "")
        sub = str(idx.data(Qt.UserRole) or "")

        p.setFont(theme.font(14.5, QFont.DemiBold if selected else QFont.Normal))
        p.setPen(C_ACCENT_TEXT if selected else C_TEXT)
        fm = p.fontMetrics()
        p.drawText(QRectF(r.left() + 14, r.top() + 8, r.width() - 28, 22),
                   Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(name, Qt.ElideRight, int(r.width() - 28)))

        p.setFont(theme.font(12.5))
        p.setPen(QColor("#4E8B77") if selected else C_MUTED)
        fm2 = p.fontMetrics()
        p.drawText(QRectF(r.left() + 14, r.top() + 31, r.width() - 28, 18),
                   Qt.AlignLeft | Qt.AlignVCenter,
                   fm2.elidedText(sub, Qt.ElideRight, int(r.width() - 28)))
        p.restore()


QSS = theme.QSS_CMD





class CmdManager(QWidget):
    """语音指令管理窗口。saved(n) 在落盘后发出，主程序据此重载指令表。"""

    saved = Signal(int)

    def __init__(self, cmds_path: str, app_index=None, arrow_path: str = "",
                 parent=None):
        super().__init__(parent, Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(WIN_W, WIN_H)
        self.setWindowTitle("语音指令 · 腕麦")
        self.setStyleSheet(QSS.replace("__ARROW__", arrow_path.replace("\\", "/")))
        self.setMouseTracking(True)

        self.store = CmdStore(cmds_path)
        self.app_index = app_index
        self._cur = -1
        self._loading = False
        self._dirty = False

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 18)
        root.setSpacing(10)

        root.addWidget(self._build_bar())
        root.addLayout(self._build_body(), 1)
        root.addWidget(self._build_footer())

        self._reload_list()

    # ---------------------------------------------------------------- 外观
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        body = QRectF(6, 6, WIN_W - 12, WIN_H - 12)
        rad = 22.0
        p.setPen(Qt.NoPen)
        for i in (6, 5, 4, 3, 2):
            r = body.adjusted(-i * 0.5, -i * 0.5 + 2, i * 0.5, i * 0.5 + 3)
            p.setBrush(QColor(31, 46, 42, 13 - i * 2))
            p.drawRoundedRect(r, rad + i * 0.5, rad + i * 0.5)
        p.setBrush(C_BG_TOP)
        p.drawRoundedRect(body, rad, rad)
        # 很淡的青绿渐变，和主窗一个调子
        from PySide6.QtGui import QLinearGradient
        g = QLinearGradient(body.topLeft(), body.bottomLeft())
        g.setColorAt(0.0, QColor(127, 227, 192, 34))
        g.setColorAt(0.45, QColor(127, 227, 192, 0))
        g.setColorAt(1.0, C_BG_BOT)
        p.setBrush(g)
        p.drawRoundedRect(body, rad, rad)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(C_ACCENT_EDGE, 1))
        p.drawRoundedRect(body, rad, rad)

    def _build_bar(self) -> QWidget:
        bar = _TitleBar(self)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(10, 6, 6, 0)
        lay.setSpacing(12)

        t = QLabel("语音指令")
        t.setObjectName("title")
        lay.addWidget(t)

        s = QLabel("说「腕麦」+ 说法 → 做下面这件事")
        s.setObjectName("sub")
        s.setAlignment(Qt.AlignLeft | Qt.AlignBottom)
        lay.addWidget(s, 1)

        btn_x = QPushButton("×")
        btn_x.setObjectName("xbtn")
        btn_x.setFixedSize(32, 32)
        btn_x.setCursor(Qt.PointingHandCursor)
        f = QFont("Microsoft YaHei")
        f.setPixelSize(20)
        btn_x.setFont(f)
        btn_x.clicked.connect(self.close)
        lay.addWidget(btn_x)
        return bar

    def _build_body(self) -> QHBoxLayout:
        body = QHBoxLayout()
        body.setSpacing(22)

        # ---- 左：列表
        left = QVBoxLayout()
        left.setSpacing(8)
        self.list = QListWidget()
        self.list.setMinimumWidth(372)
        self.list.setMaximumWidth(372)
        self.list.setItemDelegate(_CmdDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setUniformItemSizes(True)
        self.list.setWordWrap(False)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.currentRowChanged.connect(self._on_row)
        left.addWidget(self.list, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_new = QPushButton("＋ 新建")
        self.btn_new.clicked.connect(self._on_new)
        self.btn_new.setCursor(Qt.PointingHandCursor)
        self.btn_del = QPushButton("删除")
        self.btn_del.setObjectName("ghost")
        self.btn_del.clicked.connect(self._on_delete)
        self.btn_del.setCursor(Qt.PointingHandCursor)
        row.addWidget(self.btn_new)
        row.addWidget(self.btn_del)
        row.addStretch(1)
        left.addLayout(row)
        body.addLayout(left, 0)

        # ---- 右：表单
        right = QVBoxLayout()
        right.setSpacing(7)
        right.setContentsMargins(6, 0, 0, 0)

        def field(text):
            lb = QLabel(text)
            lb.setObjectName("field")
            return lb

        right.addWidget(field("这条指令叫什么"))
        self.ed_name = QLineEdit()
        self.ed_name.setPlaceholderText("例如：打开哔哩哔哩")
        self.ed_name.textChanged.connect(self._on_edit)
        right.addWidget(self.ed_name)

        right.addSpacing(6)
        right.addWidget(field("怎么喊它（每行一种说法，说「腕麦 + 其中任意一条」就触发）"))
        self.ed_say = QPlainTextEdit()
        self.ed_say.setPlaceholderText("打开哔哩哔哩\n哔哩哔哩\nb站")
        self.ed_say.setFixedHeight(104)
        self.ed_say.textChanged.connect(self._on_edit)
        right.addWidget(self.ed_say)

        right.addSpacing(6)
        right.addWidget(field("要做什么"))
        self.cb_kind = QComboBox()
        for key, label in KINDS:
            self.cb_kind.addItem(label, key)
        self.cb_kind.currentIndexChanged.connect(self._on_kind)
        right.addWidget(self.cb_kind)

        # 目标：文本 / 媒体键 两种输入形态
        self.target_box = QStackedWidget()
        self.target_box.setFixedHeight(44)

        page_text = QWidget()
        tl = QHBoxLayout(page_text)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(8)
        self.ed_target = QLineEdit()
        self.ed_target.setPlaceholderText("exe 路径，或程序名")
        self.ed_target.textChanged.connect(self._on_edit)
        tl.addWidget(self.ed_target, 1)
        self.btn_browse = QPushButton("浏览…")
        self.btn_browse.setObjectName("ghost")
        self.btn_browse.setFixedWidth(84)
        self.btn_browse.setCursor(Qt.PointingHandCursor)
        self.btn_browse.clicked.connect(self._on_browse)
        tl.addWidget(self.btn_browse)
        self.target_box.addWidget(page_text)

        page_media = QWidget()
        ml = QHBoxLayout(page_media)
        ml.setContentsMargins(0, 0, 0, 0)
        self.cb_media = QComboBox()
        for key, label in MEDIA:
            self.cb_media.addItem(label, key)
        self.cb_media.currentIndexChanged.connect(self._on_edit)
        ml.addWidget(self.cb_media, 1)
        self.target_box.addWidget(page_media)

        right.addWidget(self.target_box)

        self.lb_tip = QLabel("")
        self.lb_tip.setObjectName("tip")
        self.lb_tip.setWordWrap(True)
        right.addWidget(self.lb_tip)

        right.addStretch(1)

        card = QWidget()
        card.setObjectName("card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 14, 16, 18)
        cl.setSpacing(9)
        head = QLabel("怎么填更容易被听懂")
        head.setObjectName("cardTitle")
        cl.addWidget(head)
        hint = QLabel(
            "·  说法写短：「打开微信」比「帮我打开一下微信」稳得多。\n"
            "·  同义词多写几行：哔哩哔哩 / b站 / 小破站，喊哪个都认。\n"
            "·  软件开不出来，就用「浏览…」选它的 exe，再点「测试一下」验证。\n"
            "·  表里没写的软件，说「打开 + 名字」也会按系统已装清单试着打开。")
        hint.setObjectName("cardBody")
        hint.setWordWrap(True)
        hint.setMinimumHeight(96)
        cl.addWidget(hint)
        right.addWidget(card)
        body.addLayout(right, 1)
        return body

    def _build_footer(self) -> QWidget:
        wrap = QWidget()
        lay = QHBoxLayout(wrap)
        lay.setContentsMargins(2, 0, 2, 0)
        lay.setSpacing(10)
        self.lb_status = QLabel("改动点「保存」后立刻生效，不用重启腕麦")
        self.lb_status.setObjectName("status")
        lay.addWidget(self.lb_status, 1)

        self.btn_test = QPushButton("测试一下")
        self.btn_test.setObjectName("ghost")
        self.btn_test.setCursor(Qt.PointingHandCursor)
        self.btn_test.clicked.connect(self._on_test)
        lay.addWidget(self.btn_test)

        self.btn_save = QPushButton("保存")
        self.btn_save.setObjectName("primary")
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.clicked.connect(self._on_save)
        lay.addWidget(self.btn_save)
        return wrap

    # ---------------------------------------------------------------- 列表
    def _reload_list(self, keep: int = 0):
        self._loading = True
        self.list.clear()
        for c in self.store.items:
            item = QListWidgetItem()
            item.setData(Qt.DisplayRole, c.get("name") or "（未命名）")
            item.setData(Qt.UserRole, describe(c.get("do") or {}))
            self.list.addItem(item)
        self._loading = False
        if self.store.items:
            row = max(0, min(keep, len(self.store.items) - 1))
            self.list.setCurrentRow(row)
            self._fill(row)
        else:
            self._cur = -1
            self._clear_form()

    def _clear_form(self):
        self._loading = True
        self.ed_name.setText("")
        self.ed_say.setPlainText("")
        self.ed_target.setText("")
        self._loading = False
        self.ed_name.setEnabled(False)
        self.ed_say.setEnabled(False)
        self.ed_target.setEnabled(False)
        self.cb_kind.setEnabled(False)
        self.cb_media.setEnabled(False)
        self.btn_browse.setEnabled(False)
        self.btn_test.setEnabled(False)

    def _enable_form(self, on: bool):
        for w in (self.ed_name, self.ed_say, self.ed_target, self.cb_kind,
                  self.cb_media, self.btn_browse, self.btn_test):
            w.setEnabled(on)

    def _on_row(self, row: int):
        if self._loading or row == self._cur:
            return
        self._stash()                    # 切换前把刚改的写回内存，绝不丢
        self._cur = row
        self._fill(row)

    def _fill(self, row: int):
        if not (0 <= row < len(self.store.items)):
            self._clear_form()
            return
        c = self.store.items[row]
        do = c.get("do") or {}
        kind = do.get("type") or "app"
        self._enable_form(True)

        self._loading = True
        self.ed_name.setText(c.get("name") or "")
        self.ed_say.setPlainText("\n".join(c.get("say") or []))
        idx = self.cb_kind.findData(kind)
        self.cb_kind.setCurrentIndex(idx if idx >= 0 else 0)
        if kind == "media":
            mi = self.cb_media.findData(do.get("target") or "play_pause")
            self.cb_media.setCurrentIndex(mi if mi >= 0 else 0)
        else:
            self.ed_target.setText(do.get("target") or "")
        self.target_box.setCurrentIndex(1 if kind == "media" else 0)
        self.btn_browse.setVisible(kind == "app")
        self.lb_tip.setText(_TIP.get(kind, ""))
        self._loading = False
        self._dirty = False

    def _on_kind(self, _i):
        kind = self.cb_kind.currentData() or "app"
        self.target_box.setCurrentIndex(1 if kind == "media" else 0)
        self.btn_browse.setVisible(kind == "app")
        self.lb_tip.setText(_TIP.get(kind, ""))
        if not self._loading:
            self._on_edit()

    def _on_edit(self, *a):
        if self._loading:
            return
        self._dirty = True
        self._stash()
        self._update_row_hint()

    def _update_row_hint(self):
        row = self._cur
        if not (0 <= row < self.list.count()):
            return
        it = self.list.item(row)
        name = self.ed_name.text().strip() or "（未命名）"
        it.setData(Qt.DisplayRole, name)
        it.setData(Qt.UserRole, describe(self._collect_do()))
        self.list.viewport().update()

    def _collect_do(self) -> dict:
        kind = self.cb_kind.currentData() or "app"
        if kind == "media":
            return {"type": "media", "target": self.cb_media.currentData()}
        target = self.ed_target.text().strip()
        do = {"type": kind, "target": target}
        # 媒体键才用 times；别的类型别带残留字段
        return do

    def _stash(self):
        """把表单内容写回内存里的那条，不落盘、不校验。"""
        if not (0 <= self._cur < len(self.store.items)):
            return
        c = self.store.items[self._cur]
        c["name"] = self.ed_name.text().strip() or "（未命名）"
        says = [ln.strip() for ln in self.ed_say.toPlainText().splitlines() if ln.strip()]
        c["say"] = says or [c["name"]]
        old = c.get("do") or {}
        new = self._collect_do()
        if new.get("type") == "media" and old.get("type") == "media":
            if old.get("times"):
                new["times"] = old["times"]      # 音量加 ×4 这种设置别弄丢
        c["do"] = new

    # ---------------------------------------------------------------- 动作
    def _on_new(self):
        self._stash()
        self.store.items.append({
            "name": "新指令",
            "say": [],
            "do": {"type": "app", "target": ""},
        })
        self._cur = -1
        self._reload_list(len(self.store.items) - 1)
        self.ed_name.setFocus()
        self.ed_name.selectAll()
        self.lb_status.setText("填好名字和说法 → 选动作 → 「测试一下」→「保存」")

    def _on_delete(self):
        row = self.list.currentRow()
        if not (0 <= row < len(self.store.items)):
            return
        name = self.store.items[row].get("name") or "这条"
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(self)
        box.setWindowTitle("删除指令")
        box.setText(f"删掉「{name}」？")
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        if box.exec() != QMessageBox.Yes:
            return
        self.store.items.pop(row)
        self._cur = -1
        self._reload_list(max(0, row - 1))
        self._dirty = True
        self.lb_status.setText(f"已删掉「{name}」，记得点保存")

    def _on_browse(self):
        start = self.ed_target.text().strip()
        if not (start and os.path.exists(start)):
            for guess in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                          os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
                if os.path.isdir(guess):
                    start = guess
                    break
            else:
                start = ""
        path, _ = QFileDialog.getOpenFileName(
            self, "选要打开的程序", start,
            "程序 (*.exe *.bat *.cmd *.lnk);;所有文件 (*.*)")
        if path:
            self.ed_target.setText(os.path.normpath(path))
            if not self.ed_name.text().strip() or self.ed_name.text().strip() == "新指令":
                stem = os.path.splitext(os.path.basename(path))[0]
                self.ed_name.setText(f"打开{stem}")
            self._stash()
            self._update_row_hint()

    def _on_test(self):
        do = self._collect_do()
        target = do.get("target") or ""
        if not target:
            self.lb_status.setText("先填好「要做什么」后面的目标，再测试")
            return
        try:
            from voicecmd import Executor
            detail = Executor(self.app_index).run(do)
        except Exception as e:
            self.lb_status.setText(f"没成功：{e}")
            return
        self.lb_status.setText(f"已执行 {describe(do)}（{time.strftime('%H:%M:%S')}）")
        self.lb_status.setToolTip(str(detail))

    def _on_save(self):
        self._stash()
        if not self.store.items:
            self.lb_status.setText("指令表是空的，先「新建」一条")
            return
        bad = [i + 1 for i, c in enumerate(self.store.items)
               if not (c.get("do") or {}).get("target")]
        try:
            self.store.save()
        except Exception as e:
            self.lb_status.setText(f"保存失败：{e}")
            return
        self._dirty = False
        if bad:
            self.lb_status.setText(
                f"已保存 {len(self.store.items)} 条（第 {'、'.join(map(str, bad))} 条还没填目标）")
        else:
            self.lb_status.setText(f"已保存 {len(self.store.items)} 条，立刻可用")
        self.saved.emit(len(self.store.items))
        self._reload_list(self._cur if self._cur >= 0 else 0)

    def closeEvent(self, e):
        if self._dirty:
            try:
                self._stash()
                self.store.save()
                self.saved.emit(len(self.store.items))
            except Exception:
                pass
        e.accept()
