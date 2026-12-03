# -*- coding: utf-8 -*-
"""setup_check.py — 腕麦的连接自检

新电脑第一次打开腕麦，十次里有九次不是软件坏了，而是「手表和电脑不在同一个网」。
这个窗口把当前状态摊开讲清楚，并且直接给出下一步能点的按钮：

    电脑怎么联网的  →  手表有没有连进来  →  该怎么办

三种典型场景都在这里兜住：

    1. 电脑和手表都在 Wi-Fi 上            → 直接用，不用管
    2. 电脑插网线、手表在 Wi-Fi 上        → 同一台路由器就通；不通就送 Wi-Fi 密码过去
    3. 电脑插网线、手表还没联网          → 蓝牙递送 Wi-Fi，或者手动填一份

蓝牙那条路有个前提：手表必须和这台电脑配对过一次（一次性，之后自动）。
配对不上的原因在窗口里会直说，不让用户去猜。
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout, QWidget)

import theme

# 三种结论：ok 绿 / warn 琥珀 / danger 红
TONE = {
    "ok": ("#1D9E75", "#E7F7F1"),
    "warn": ("#BA7517", "#FAEEDA"),
    "danger": ("#E24B4A", "#FCEBEB"),
}


def diagnose(net: dict, bt_ready: bool, peer_seen: bool, paired_hint: bool = False):
    """把当前状态翻成一句人话。

    返回 (tone, 标题, 正文, 建议动作列表)
    动作取值：push_bt / manual_wifi / recheck
    """
    ip = (net or {}).get("ip") or ""
    on_wifi = bool((net or {}).get("on_wifi"))
    ssid = (net or {}).get("ssid") or ""

    if not ip:
        return ("danger", "电脑还没联网",
                "腕麦要靠电脑和手表之间的局域网传输，电脑自己没网就没法继续。"
                "请先插好网线或连上 Wi-Fi，然后点「重新检测」。",
                ["recheck"])

    if on_wifi:
        if peer_seen:
            return ("ok", f"电脑在 Wi-Fi「{ssid}」上，手表也连进来了",
                    "两边都通了，按住手表上的麦克风说话就行。文字会经虚拟声卡送进输入法。",
                    ["recheck"])
        return ("warn", f"电脑在 Wi-Fi「{ssid}」上，还没等到手表",
                f"让手表也连「{ssid}」这个 Wi-Fi（手表：设置 → WLAN）。"
                "连上后按住麦克风，腕麦会自动收到它。"
                "如果手表连的是别的网络，两边不在同一网段，永远收不到。",
                ["recheck"])

    # 纯有线
    if peer_seen:
        return ("ok", f"电脑走网线（{ip}），手表已经连进来了",
                "手表的 Wi-Fi 和电脑的网线接在同一台路由器后面，属于同一网段，可以正常使用。",
                ["recheck"])

    if bt_ready:
        return ("warn", f"电脑走网线（{ip}），手表还没连进来",
                "可以先试「用蓝牙帮手表联网」：腕麦把电脑存过的 Wi-Fi 名字和密码"
                "通过蓝牙一次发给手表，手表自己挑一个能连的连上。"
                "前提是手表已经和这台电脑配对过一次。",
                ["push_bt", "manual_wifi", "recheck"])

    return ("warn", f"电脑走网线（{ip}），手表还没连进来",
            "蓝牙通道没起来（电脑可能没有蓝牙适配器）。那就手动告诉腕麦："
            "家里 Wi-Fi 叫什么、密码多少，腕麦会在手表连上来时转给它。"
            "也可以绕开路由器，让手表和电脑用同一根数据线走 USB。",
            ["manual_wifi", "recheck"])


class _Card(QWidget):
    """结论卡片：左边一条色带，右边标题 + 正文。高度随文字自适应。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tone = "warn"
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 20, 22, 20)
        lay.setSpacing(8)

        self.lb_title = QLabel()
        self.lb_title.setWordWrap(True)
        self.lb_title.setStyleSheet(
            "font-size:15px;font-weight:600;color:%s;background:transparent;" % theme.TEXT)
        lay.addWidget(self.lb_title)

        self.lb_body = QLabel()
        self.lb_body.setWordWrap(True)
        self.lb_body.setTextFormat(Qt.RichText)
        self.lb_body.setStyleSheet(
            "font-size:12px;color:%s;background:transparent;" % theme.TEXT_SUB)
        lay.addWidget(self.lb_body)

    def set_state(self, tone: str, title: str, body: str):
        self.tone = tone
        self.lb_title.setText(title)
        self.lb_body.setText(
            '<div style="line-height:172%%;">%s</div>' % body.replace("\n", "<br/>"))
        self.updateGeometry()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)

        path = QPainterPath()
        path.addRoundedRect(r, 14, 14)
        p.fillPath(path, QColor("#FFFFFF"))
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawPath(path)

        color, _soft = TONE.get(self.tone, TONE["warn"])
        bar = QRectF(r.left(), r.top() + 14, 4, r.height() - 28)
        p.fillRect(bar, QColor(color))


class ManualWifiDialog(QDialog):
    """手动填一份 Wi-Fi：电脑没存过、用户又知道密码时用。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("手动填写 Wi-Fi")
        self.setMinimumWidth(420)
        self.setStyleSheet(
            "QDialog{background:#FFFFFF;}"
            "QLabel{color:%s;font-size:13px;}" % theme.TEXT
            + "QLineEdit{border:1px solid %s;border-radius:8px;padding:8px 10px;"
              "font-size:14px;color:%s;}" % (theme.LINE, theme.TEXT)
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(10)

        lay.addWidget(QLabel("Wi-Fi 名称（SSID）"))
        self.ed_ssid = QLineEdit()
        self.ed_ssid.setPlaceholderText("例如 HomeWiFi")
        lay.addWidget(self.ed_ssid)

        lay.addWidget(QLabel("Wi-Fi 密码"))
        self.ed_psk = QLineEdit()
        self.ed_psk.setEchoMode(QLineEdit.Password)
        self.ed_psk.setPlaceholderText("至少 8 位")
        lay.addWidget(self.ed_psk)

        tip = QLabel("填好后，腕麦会在手表通过蓝牙连上来时把这份配置转给它。"
                     "手表只会加入 Wi-Fi，密码不会上传到任何服务器。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:%s;font-size:12px;" % theme.MUTED)
        lay.addWidget(tip)

        row = QHBoxLayout()
        row.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("保存")
        btn_ok.setDefault(True)
        btn_ok.clicked.connect(self._ok)
        for b in (btn_cancel, btn_ok):
            b.setMinimumWidth(84)
            b.setMinimumHeight(32)
        btn_ok.setStyleSheet(
            "QPushButton{background:%s;color:white;border:none;border-radius:8px;"
            "font-size:13px;}QPushButton:hover{background:%s;}"
            % (theme.ACCENT, theme.ACCENT_DEEP))
        btn_cancel.setStyleSheet(
            "QPushButton{background:#F1F4F2;color:%s;border:none;border-radius:8px;"
            "font-size:13px;}" % theme.TEXT_SUB)
        row.addWidget(btn_cancel)
        row.addWidget(btn_ok)
        lay.addLayout(row)

    def _ok(self):
        if not self.ed_ssid.text().strip():
            self.ed_ssid.setFocus()
            return
        self.accept()

    def values(self):
        return self.ed_ssid.text().strip(), self.ed_psk.text()


class SetupDialog(QDialog):
    """连接自检窗口。

    on_action(name, payload) 由调用方处理：
        name == "push_bt"       → 立刻让手表同步一次（payload 为 None）
        name == "manual_wifi"   → payload = (ssid, psk)
        name == "recheck"       → 重新探测，返回值 (net, bt_ready, peer_seen)
    """

    def __init__(self, state, on_action, parent=None):
        super().__init__(parent)
        self.net, self.bt_ready, self.peer_seen = state
        self.on_action = on_action
        self._drag = None

        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedWidth(560)

        self._build()
        self._refresh()

    # ---- 界面
    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 20)
        lay.setSpacing(14)

        head = QLabel("连接自检")
        head.setStyleSheet(
            "color:%s;font-size:18px;font-weight:600;" % theme.TEXT)
        lay.addWidget(head)

        sub = QLabel("第一次用腕麦时先看这里：手表和电脑必须在同一个局域网里。")
        sub.setStyleSheet("color:%s;font-size:12px;" % theme.MUTED)
        lay.addWidget(sub)

        self.card = _Card()
        lay.addWidget(self.card)

        # 三行状态
        self.lb_state = QLabel()
        self.lb_state.setWordWrap(False)
        self.lb_state.setFixedHeight(36)
        self.lb_state.setStyleSheet(
            "color:%s;font-size:12px;background:%s;border-radius:8px;padding:0 10px;"
            % (theme.TEXT_SUB, "#F6FAF8"))
        lay.addWidget(self.lb_state)

        # 按钮
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_bt = QPushButton("用蓝牙帮手表联网")
        self.btn_bt.clicked.connect(lambda: self._act("push_bt"))
        self.btn_wifi = QPushButton("手动填写 Wi-Fi")
        self.btn_wifi.clicked.connect(lambda: self._act("manual_wifi"))
        self.btn_re = QPushButton("重新检测")
        self.btn_re.clicked.connect(lambda: self._act("recheck"))
        self.btn_ok = QPushButton("知道了")
        self.btn_ok.clicked.connect(self.accept)

        self.btn_ok.setStyleSheet(
            "QPushButton{background:%s;color:white;border:none;border-radius:8px;"
            "font-size:13px;}QPushButton:hover{background:%s;}"
            % (theme.ACCENT, theme.ACCENT_DEEP))
        for b in (self.btn_bt, self.btn_wifi, self.btn_re):
            b.setStyleSheet(
                "QPushButton{background:#F1F4F2;color:%s;border:none;border-radius:8px;"
                "font-size:13px;}QPushButton:hover{background:#E7F7F1;color:%s;}"
                % (theme.TEXT_SUB, theme.ACCENT_TEXT))
        for b in (self.btn_bt, self.btn_wifi, self.btn_re, self.btn_ok):
            b.setMinimumHeight(34)
            b.setCursor(Qt.PointingHandCursor)
            row.addWidget(b)
        lay.addLayout(row)

    def _refresh(self):
        tone, title, body, actions = diagnose(
            self.net, self.bt_ready, self.peer_seen)
        self.card.set_state(tone, title, body)
        self.btn_bt.setVisible("push_bt" in actions)
        self.btn_wifi.setVisible("manual_wifi" in actions)
        self._show_state()
        self.adjustSize()

    def _show_state(self):
        net = self.net or {}
        ip = net.get("ip") or ""
        if net.get("on_wifi"):
            netline = "Wi-Fi「%s」· %s" % (net.get("ssid") or "未命名", ip)
        elif ip:
            netline = "有线 · %s" % ip
        else:
            netline = "未联网"
        btline = "蓝牙就绪" if self.bt_ready else "蓝牙不可用"
        wline = "手表已连接" if self.peer_seen else "手表未连接"
        self.lb_state.setText("　%s　·　%s　·　%s" % (netline, btline, wline))

    def _act(self, name):
        if name == "manual_wifi":
            dlg = ManualWifiDialog(self)
            if dlg.exec() == QDialog.Accepted:
                ssid, psk = dlg.values()
                if ssid:
                    self.on_action("manual_wifi", (ssid, psk))
                    self.peer_seen = self.peer_seen
                    self._refresh()
            return
        result = self.on_action(name, None)
        if name == "recheck" and result:
            self.net, self.bt_ready, self.peer_seen = result
            self._refresh()

    # ---- 无边框窗口拖动
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.position().y() < 64:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            e.accept()

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)
            e.accept()

    def mouseReleaseEvent(self, e):
        self._drag = None

    # ---- 背景
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 18, 18)
        p.fillPath(path, QColor(theme.BG_TOP))
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawPath(path)
