# -*- coding: utf-8 -*-
"""
receiver_app.py — 腕麦 · 电脑端接收器（桌面 App 版）

和 host_receiver.py 是同一套协议、同一条链路，只是把黑框命令行换成了一个窗口：

    ┌──────────────────────────────────────────────┐
    │  ● 腕麦                      等待手表 / 已连接 │
    │                                              │
    │      ◜◝        输出设备  [ CABLE Input  ▾ ]   │
    │    ◟ ◠ ◞       音量增益  ──────●────  ×8     │
    │   实时电平      保存录音  [开]                │
    │                鼠标键盘  [开]                │
    │                                              │
    │  192.168.1.204              [ 开始接收 ]      │
    │  UDP 9000 · 同一 Wi-Fi                        │
    │  等待手表按住说话…                            │
    └──────────────────────────────────────────────┘

手表端一行代码都不用改：协议还是 WMU1 / WMUE / WMC1。

用法：
    pythonw receiver_app.py        # 无控制台（日常用打包好的 腕麦.exe）
    python  receiver_app.py -v     # 带日志
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import math
import os
import socket
import sys
import threading
import time
import traceback
import wave
from datetime import datetime

import numpy as np
from PySide6.QtCore import (QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer,
                            Signal)
from PySide6.QtGui import (QActionGroup, QColor, QFont, QFontMetrics, QIcon,
                           QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QRadialGradient)
from PySide6.QtWidgets import (QApplication, QComboBox, QMenu, QSlider,
                               QSystemTrayIcon, QWidget)

import host_receiver as hr
import netshare
import setup_check
import autostart
import apps
import voicecmd
import cmd_ui
import theme

def _app_dir() -> str:
    """exe 版的落脚点。

    PyInstaller 把 py 文件和依赖解压到临时目录，__file__ 指向那里；
    但配置、日志、录音必须落在 exe 旁边，否则每次启动都换个新文件夹，
    用户的设置会「自己没了」、录音也永远找不到。
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


APP_DIR = _app_dir()
CFG_PATH = os.path.join(APP_DIR, "receiver_app.json")
LOG_PATH = os.path.join(APP_DIR, "receiver_app.log")
# 第二个实例留个旗子，让已经在跑的那个把窗口顶到前面来
SHOW_FLAG = os.path.join(APP_DIR, ".show_window")
CMDS_PATH = os.path.join(APP_DIR, "commands.json")
VOICE_LOG = os.path.join(APP_DIR, "voice_log.txt")
# 「打开 XX」查的软件清单，扫一次存这儿，托盘里能重建
APPS_PATH = os.path.join(APP_DIR, "apps.json")

# 录音目录在 host_receiver 里是跟着它的 __file__ 算的，打包后同样要纠正过来
if getattr(sys, "frozen", False):
    hr.OUT_DIR = os.path.join(APP_DIR, "captures")

PORT = hr.AUDIO_PORT
DISC_PORT = hr.DISCOVERY_PORT
OUT_DIR = hr.OUT_DIR

# 窗口尺寸：560×556 → 700×660 → 700×700（连接卡片多了一行「转盘滚轮」）。
# 所有坐标都在下面这套常量里算出来，改尺寸只要改这几个数，不会有一半控件留在原地。
WIN_W, WIN_H = 700, 700

PAD = 32                       # 内容区左右边距
BODY = QRectF(6, 6, WIN_W - 12, WIN_H - 12)

# 头部
HEAD_Y = 24
LOGO = QRectF(PAD, HEAD_Y + 2, 38, 38)

# 左：电平表
METER_SIZE = 220
METER_POS = (PAD + 4, 112)

# 右：设置卡片
CARD_L = WIN_W - PAD - 396     # 272
CARD_T, CARD_W, CARD_H = 96, 396, 252
CARD_R = CARD_L + CARD_W       # 668
CARD_PAD = CARD_L + 20         # 292
CARD_IN = CARD_R - 20          # 648

# 设置卡里四行的纵向位置（改字号时只调这几个数）
ROW0_Y = CARD_T + 18           # 114 输出设备
COMBO_Y, COMBO_H = ROW0_Y + 24, 40          # 138 / 40
SEP1_Y = 188
ROW1_Y = 196                   # 音量增益
SLIDER_Y, SLIDER_H = ROW1_Y + 24, 26        # 220 / 26
SEP2_Y = 256
ROW2_Y = 264                   # 保存录音
SW1_Y = ROW2_Y - 4             # 260
SEP3_Y = 296
ROW3_Y = 304                   # 鼠标键盘
SW2_Y = ROW3_Y - 4             # 300

# 连接卡片（电脑网络 / 蓝牙分享 / 开机自启动 / 转盘滚轮）
CONN = QRectF(PAD, 372, WIN_W - PAD * 2, 166)
CONN_L = CONN.left() + 20      # 52
CONN_V = CONN_L + 94           # 146  值的起始 x
CONN_R = CONN.right() - 20     # 648  卡片右内边距
ROW_A, ROW_B, ROW_C, ROW_D = 398, 434, 470, 506
CONN_SEP = (416, 452, 488)

# 第四行：转盘滚轮。滑条在开关前面，跟上面三行同一个横向节奏
WHEEL_SW_X = CONN_R - 50                 # 598  加速开关
WHEEL_SL = QRectF(CONN_V, ROW_D - 13, 284, 26)
WHEEL_VAL = QRectF(CONN_V + 284 + 10, ROW_D - 11, 46, 22)
WHEEL_NOTE = QRectF(500, ROW_D - 11, 86, 22)

# 底部
FOOT_SEP_Y = 562
IP_Y = 578
SUB_Y = 610
BTN = QRectF(CARD_R - 202, 574, 202, 54)
STATUS_Y = 640
CMD_LINK_W = 118

# 颜色统一放在 theme.py，两个窗口共用一套
C_BG_TOP = theme.C_BG_TOP
C_BG_BOT = theme.C_BG_BOT
C_CARD = theme.C_CARD
C_SOFT = theme.C_SOFT
C_LINE = theme.C_LINE
C_LINE_SOFT = theme.C_LINE_SOFT
C_ACCENT = theme.C_ACCENT
C_ACCENT_DEEP = theme.C_ACCENT_DEEP
C_ACCENT_LIGHT = theme.C_ACCENT_LIGHT
C_ACCENT_TEXT = theme.C_ACCENT_TEXT
C_ACCENT_SOFT = theme.C_ACCENT_SOFT
C_ACCENT_EDGE = theme.C_ACCENT_EDGE
C_TEXT = theme.C_TEXT
C_TEXT_SUB = theme.C_TEXT_SUB
C_MUTED = theme.C_MUTED
C_HINT = theme.C_HINT
C_REC = theme.C_REC
C_REC_TEXT = theme.C_REC_TEXT
C_WARN = theme.C_WARN
C_INK = theme.C_INK

# 转盘滚轮的出厂值：0.6× ≈ 转一格滚 0.6 行（1.0× 正好一行）。
# 先从慢的起步，觉得慢把窗口里那条滑条往右拖就行。
SCROLL_GAIN_DEFAULT = 0.6
SCROLL_STEP_MIN, SCROLL_STEP_MAX = 2, 30      # 滑条档位：0.2× – 3.0×

DEFAULT_CFG = {
    "device": "CABLE Input",
    "gain": 8,
    "save": True,
    "control": True,
    "auto_start": True,
    "x": None, "y": None,
}


def load_cfg() -> dict:
    cfg = dict(DEFAULT_CFG)
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f) or {})
    except Exception:
        pass
    return cfg


def save_cfg(cfg: dict) -> None:
    try:
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ---------------------------------------------------------------- 接收引擎


class Session:
    """一路推流：乱序重排 + 抖动缓冲 + 落盘 + 电平回调。与手表端一一对应。"""

    def __init__(self, addr, router, save, on_level, on_info):
        self.addr = addr
        self.router = router
        self.save = save
        self.on_level = on_level
        self.on_info = on_info
        self.rate = 16000
        self.next_seq = None
        self.pending = {}
        self.pcm = bytearray()
        self.acked = False
        self.last = time.time()
        self.t0 = time.time()
        self.lost = 0

    def _emit(self, payload: bytes):
        if not payload:
            return
        self.pcm.extend(payload)
        if self.router is not None:
            self.router.feed(payload, self.rate)
        try:
            x = np.frombuffer(payload, dtype=np.int16).astype(np.float32) / 32768.0
            if x.size:
                self.on_level(float(np.sqrt(np.mean(x * x))))
        except Exception:
            pass

    def push(self, seq: int, payload: bytes):
        self.last = time.time()
        if self.next_seq is None:
            self.next_seq = seq
        if seq < self.next_seq:
            return
        self.pending[seq] = payload
        if seq - self.next_seq + 1 < hr.JITTER_PKTS:
            return
        while self.pending:
            if self.next_seq in self.pending:
                self._emit(self.pending.pop(self.next_seq))
                self.next_seq += 1
                continue
            nxt = min(self.pending)
            if nxt > self.next_seq:
                self.lost += nxt - self.next_seq
                self.next_seq = nxt
            else:
                break

    def flush(self):
        while self.pending:
            nxt = min(self.pending)
            if self.next_seq is not None and nxt > self.next_seq:
                self.lost += nxt - self.next_seq
            self.next_seq = nxt
            self._emit(self.pending.pop(nxt))
            self.next_seq += 1

    def finish(self):
        self.flush()
        dur = len(self.pcm) / 2 / self.rate
        if self.save and dur >= 0.05:
            path = os.path.join(OUT_DIR,
                                datetime.now().strftime("rec_%Y%m%d_%H%M%S.wav"))
            try:
                os.makedirs(OUT_DIR, exist_ok=True)
                with wave.open(path, "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(self.rate)
                    w.writeframes(bytes(self.pcm))
            except Exception as e:
                self.on_info(f"保存失败: {e}")
        return dur, self.lost


class Engine(QObject):
    """把 asyncio 收包循环装进后台线程，用信号跟界面说话。"""

    sig_level = Signal(float)      # 0..1 RMS
    sig_state = Signal(str)        # idle / listening / streaming
    sig_peer = Signal(str)         # 手表 IP，空串表示断开
    sig_info = Signal(str, str)    # (级别 info/ok/warn/err, 文本)

    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = dict(cfg)
        self._thread = None
        self._loop = None
        self._stop = None
        self._router = None
        self._remote = None
        self.last_data = 0.0        # 最近一次收到手表数据的时间，自检用它判断「手表来没来过」
        self._voice = None
        self._voice_talk = False
        self._apps = apps.AppIndex(APPS_PATH)

    # ---- 生命周期
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def apps_index(self):
        """给指令管理窗口用：测试「打开软件」时要能启动。"""
        return self._apps

    def start(self):
        if self.running():
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="receiver",
                                        daemon=True)
        self._thread.start()

    def stop(self):
        if self._stop is not None:
            self._stop.set()
        t = self._thread
        if t is not None:
            t.join(timeout=3.0)
        self._thread = None
        self._loop = None
        self.sig_state.emit("idle")

    def apply(self, **kw):
        """改设置：改完需要重启才生效，这里只更新副本。"""
        self.cfg.update(kw)

    def _run(self):
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._serve())
        except Exception as e:
            self.sig_info.emit("err", f"服务异常: {e}")
            traceback.print_exc()
        finally:
            try:
                loop.close()
            except Exception:
                pass

    async def _serve(self):
        self.sig_state.emit("listening")
        self.sig_info.emit("info", f"正在监听 UDP {PORT} …")

        # 输出设备
        dev = (self.cfg.get("device") or "").strip()
        if dev:
            try:
                self._router = hr.Router(dev, float(self.cfg.get("gain", 8)))
                self._router.start()
                self.sig_info.emit("ok", f"输出 → {self._router.dev_name}")
            except Exception as e:
                self._router = None
                self.sig_info.emit("warn", f"输出设备打不开：{e}")
        else:
            self.sig_info.emit("info", "只落盘，不播到声卡")

        # 鼠标键盘
        if self.cfg.get("control", True):
            try:
                self._remote = hr.Remote(
                    accel=bool(self.cfg.get("scroll_accel", True)),
                    scroll_gain=float(self.cfg.get("scroll_gain", 1.0) or 1.0),
                    scroll_invert=bool(self.cfg.get("scroll_invert", False)),
                    scroll_snap=bool(self.cfg.get("scroll_snap", False)))
                self.sig_info.emit("info", "已接管鼠标键盘（手表触控 + 转盘滚轮）")
            except Exception as e:
                self._remote = None
                self.sig_info.emit("warn", f"控制不可用: {e}")

        # 语音指令：模型加载要 0.5s 左右，扔进自己的线程，不挡收包
        if self.cfg.get("voice", True):
            self._start_voice()

        server = None
        try:
            server = await asyncio.start_server(
                self._tcp, "0.0.0.0", PORT)
        except Exception as e:
            self.sig_info.emit("warn", f"TCP {PORT} 未开（{e}）")

        tasks = [asyncio.create_task(self._udp()),
                 asyncio.create_task(self._discovery()),
                 asyncio.create_task(self._bt_audio())]
        try:
            while not self._stop.is_set():
                await asyncio.sleep(0.15)
        finally:
            for t in tasks:
                t.cancel()
            if server is not None:
                server.close()
            if self._remote is not None:
                try:
                    self._remote.release_all()
                except Exception:
                    pass
            if self._voice is not None:
                try:
                    self._voice.close()
                except Exception:
                    pass
            if self._router is not None:
                try:
                    self._router.close()
                except Exception:
                    pass

    # ---- UDP
    async def _udp(self):
        """包一层：收包协程是 create_task 起的，它抛的异常没人 await，
        会被 asyncio 悄悄存起来然后丢掉——表现就是「界面一切正常，但手表
        怎么点都没反应」。这里兜住并报到日志里。"""
        try:
            await self._udp_loop()
        except asyncio.CancelledError:
            raise
        except BaseException as e:
            print(f"{datetime.now():%H:%M:%S} [监听] UDP 收包协程退出：{e!r}")
            self.sig_info.emit("err", f"UDP 收包停止：{e}")

    async def _udp_loop(self):
        loop = asyncio.get_running_loop()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 512 * 1024)
        try:
            sock.bind(("0.0.0.0", PORT))
        except Exception as e:
            self.sig_info.emit("err", f"端口 {PORT} 被占用（可能已开着一个接收器）：{e}")
            self.sig_state.emit("idle")
            self._stop.set()
            return
        sock.setblocking(False)
        print(f"{datetime.now():%H:%M:%S} [监听] UDP {PORT} 绑定成功，开始收包")

        sessions = {}
        while not self._stop.is_set():
            try:
                data, addr = await asyncio.wait_for(
                    loop.sock_recvfrom(sock, 4096), timeout=0.25)
            except asyncio.TimeoutError:
                data = None
            except Exception:
                await asyncio.sleep(0.05)
                data = None

            if data and len(data) >= 9:
                self.last_data = time.time()
                magic = data[:4]
                if magic == hr.MAGIC_CTRL and len(data) >= hr.CTRL_LEN:
                    if self._remote is not None:
                        try:
                            self._remote.handle(
                                int.from_bytes(data[4:8], "big", signed=True),
                                data[8],
                                int.from_bytes(data[9:11], "big", signed=True),
                                int.from_bytes(data[11:13], "big", signed=True),
                                addr[0])
                        except Exception as e:
                            # 这里千万别静默：按键/滚轮失败了界面上看不出来，
                            # 只在日志里留一句话，排查时才不至于抓瞎
                            print(f"{datetime.now():%H:%M:%S} [控制] 执行失败 "
                                  f"op={data[8]}: {e}")
                elif len(data) >= hr.HDR:
                    seq = int.from_bytes(data[4:8], "big", signed=True)
                    rate = int.from_bytes(data[8:12], "big", signed=True) or 16000
                    key = addr[0]
                    if magic == hr.MAGIC_DATA:
                        body = data[hr.HDR:]
                        # 只在「按着麦克风」时做语音指令识别：这段音频照旧进 CABLE
                        # 让微信输入法打字，同时也喂一份给离线识别，命中唤醒词后
                        # 由 _voice_clear 把输入法刚打出来的那句退掉。
                        if self._voice is not None and self._remote is not None:
                            if self._remote.talking:
                                if body:
                                    if not self._voice_talk:
                                        self._voice_talk = True
                                        self._voice.start_utterance()
                                    self._voice.feed(body[-hr.FRAME_BYTES:])
                            elif self._voice_talk:
                                self._voice_talk = False
                                self._voice.end_utterance()
                                # （正常情况下这里走不到，松手时没有音频包了，
                                #   真正的收尾在下面每轮循环的状态检查里做）

                        # —— 原来的「进虚拟声卡 + 写 WAV」路径，行为不变
                        s = sessions.get(key)
                        if s is None:
                            s = Session(addr, self._router,
                                        bool(self.cfg.get("save", True)),
                                        self.sig_level.emit,
                                        lambda m: self.sig_info.emit("warn", m))
                            s.rate = rate
                            sessions[key] = s
                            self.sig_state.emit("streaming")
                            self.sig_peer.emit(addr[0])
                            self.sig_info.emit("ok", f"手表 {addr[0]} 开始说话")
                        if len(body) >= hr.FRAME_BYTES * 2:
                            s.push(seq - 1, body[:hr.FRAME_BYTES])
                            s.push(seq, body[hr.FRAME_BYTES:])
                        elif body:
                            s.push(seq, body)
                        if not s.acked:
                            s.acked = True
                            try:
                                await loop.sock_sendto(sock, b"WMOK", addr)
                            except Exception:
                                pass
                    elif magic == hr.MAGIC_END:
                        s = sessions.pop(key, None)
                        if s is not None:
                            self._finish_session(s)

            # 松手是通过控制包通知的，而那一刻之后手表就不再发音频了。
            # 所以要在这里（每轮循环都跑）发现"已经松手"，把最后半句冲刷出来，
            # 否则用户说完「小麦 打开记事本」，Vosk 还在等静音，永远不出结果。
            if self._voice is not None and self._remote is not None \
                    and self._voice_talk and not self._remote.talking:
                self._voice_talk = False
                self._voice.end_utterance()

            now = time.time()
            for key in list(sessions):
                if now - sessions[key].last > hr.IDLE_FLUSH:
                    self._finish_session(sessions.pop(key))

        for key in list(sessions):
            self._finish_session(sessions.pop(key))
        try:
            sock.close()
        except Exception:
            pass

    # ---- 语音指令
    def _start_voice(self):
        if self._voice is not None:
            return
        try:
            dirs = [os.path.join(APP_DIR, "models")]
            if getattr(sys, "_MEIPASS", None):
                dirs.insert(0, os.path.join(sys._MEIPASS, "models"))
            book = voicecmd.CommandBook(CMDS_PATH)
            self._voice = voicecmd.VoiceEngine(
                dirs, book, VOICE_LOG,
                lambda kind, text: self.sig_info.emit(
                    {"live": "info", "err": "warn"}.get(kind, "ok"), text),
                on_wake=self._voice_clear, app_index=self._apps)
            self.sig_info.emit("info", "语音指令：加载识别模型…")
        except Exception as e:
            self._voice = None
            self.sig_info.emit("warn", f"语音指令不可用: {e}")

    def _voice_clear(self, n: int):
        """识别到唤醒词：先松 Ctrl+Win 让微信输入法把这句话提交上屏，再逐字退格。

        不这么干的话，按住麦克风说「小麦 打开哔哩哔哩」，输入框里会留下
        「万麦打开哔哩哔哩」—— 小模型听错字更难看。
        """
        r = self._remote
        if r is None:
            return
        try:
            r.talk_off()
        except Exception:
            pass
        if "--no-erase" in sys.argv:      # 调试注入测试时别真去删当前窗口里的字
            return
        time.sleep(0.16)          # 等输入法把候选提交完再删，否则可能在候选框里退格
        try:
            r.erase(n)
        except Exception as e:
            self.sig_info.emit("warn", f"清理输入框失败：{e}")

    def set_voice(self, on: bool):
        """运行时开关，不用重启接收。"""
        self.cfg["voice"] = bool(on)
        if on:
            self._start_voice()
        elif self._voice is not None:
            try:
                self._voice.close()
            except Exception:
                pass
            self._voice = None
            self.sig_info.emit("info", "语音指令已关闭")

    def set_scroll(self, gain=None, invert=None, accel=None, snap=None):
        """手表转盘 → 滚轮的速度、方向、是否加速。改完立刻生效，不用重启接收。"""
        if gain is not None:
            self.cfg["scroll_gain"] = round(float(gain), 2)
            if self._remote is not None:
                self._remote.scroll_gain = max(0.1, min(4.0, float(gain)))
        if invert is not None:
            self.cfg["scroll_invert"] = bool(invert)
            if self._remote is not None:
                self._remote.scroll_invert = bool(invert)
        if accel is not None:
            self.cfg["scroll_accel"] = bool(accel)
            if self._remote is not None:
                self._remote.accel = bool(accel)
        if snap is not None:
            self.cfg["scroll_snap"] = bool(snap)
            if self._remote is not None:
                self._remote.scroll_snap = bool(snap)
        if gain is not None:
            self.sig_info.emit("ok", f"滚轮速度 ×{float(gain):.1f}")
        elif accel is not None:
            self.sig_info.emit("ok", "滚轮加速：" + ("开" if accel else "关（固定步长）"))
        elif invert is not None:
            self.sig_info.emit("ok", "滚轮方向："
                               + ("反向" if invert else "正向"))
        elif snap is not None:
            self.sig_info.emit("ok", "滚轮："
                               + ("整格（兼容老程序）" if snap else "细分"))
        try:
            save_cfg(self.cfg)
        except Exception:
            pass

    def set_scroll_live(self, gain=None, accel=None):
        """拖滑条时用：只改内存里的值和正在跑的接收端，不写盘、不刷状态栏。

        拖动过程中会连着来几十次 valueChanged，每次都 save_cfg 既卡又没必要，
        松手时再由 set_scroll 统一落盘、给一句状态。"""
        if gain is not None:
            self.cfg["scroll_gain"] = round(float(gain), 2)
            if self._remote is not None:
                self._remote.scroll_gain = max(0.1, min(4.0, float(gain)))
        if accel is not None:
            self.cfg["scroll_accel"] = bool(accel)
            if self._remote is not None:
                self._remote.accel = bool(accel)

    def reload_commands(self):
        if self._voice is not None:
            n = self._voice.reload_commands()
            self.sig_info.emit("ok", f"指令表已重载（{n} 条）")
        else:
            self.sig_info.emit("warn", "语音指令没开，先打开再重载")

    def rebuild_apps(self):
        """重扫本机装了哪些软件（说「打开 XX」时按这份清单找）。扫开始菜单约 1 秒。"""
        def work():
            try:
                n = self._apps.rebuild()
                self.sig_info.emit("ok", f"应用索引已更新：{n} 个软件可语音打开")
            except Exception as e:
                self.sig_info.emit("warn", f"重建应用索引失败：{e}")
        self.sig_info.emit("info", "正在扫描本机已装软件…")
        threading.Thread(target=work, name="apps-scan", daemon=True).start()

    def _finish_session(self, s: Session):
        dur, lost = s.finish()
        if dur >= 0.05:
            extra = f"，丢包 {lost}" if lost else ""
            self.sig_info.emit("ok", f"这一段 {dur:.1f}s{extra}")
        self.sig_state.emit("listening")
        self.sig_peer.emit("")

    # ---- TCP（USB / adb reverse 备用）
    async def _tcp(self, reader, writer):
        peer = writer.get_extra_info("peername")
        try:
            header = await asyncio.wait_for(reader.readline(), timeout=8)
        except Exception:
            writer.close()
            return
        if not header.startswith(b"RATE"):
            writer.close()
            return
        rate = 16000
        for part in header.decode("ascii", "ignore").split():
            if part.isdigit() and len(part) >= 4:
                rate = int(part)
                break
        self.sig_state.emit("streaming")
        self.sig_info.emit("ok", f"USB 通道接入 {peer}")
        pcm = bytearray()
        try:
            while not self._stop.is_set():
                chunk = await asyncio.wait_for(reader.read(8192), timeout=0.5)
                if not chunk:
                    break
                pcm.extend(chunk)
                self.last_data = time.time()
                if self._router is not None:
                    self._router.feed(chunk, rate)
        except asyncio.TimeoutError:
            pass
        except Exception:
            pass
        finally:
            writer.close()
        self.sig_state.emit("listening")
        self.sig_info.emit("ok", f"USB 结束 {len(pcm)/2/rate:.1f}s")

    # ---- 发现应答
    async def _discovery(self):
        loop = asyncio.get_running_loop()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            sock.bind(("0.0.0.0", DISC_PORT))
        except Exception as e:
            self.sig_info.emit("warn", f"发现端口 {DISC_PORT} 未开：{e}")
            return
        sock.setblocking(False)
        ip = hr.lan_ip()
        while not self._stop.is_set():
            try:
                data, addr = await asyncio.wait_for(
                    loop.sock_recvfrom(sock, 256), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            except Exception:
                await asyncio.sleep(0.1)
                continue
            if data.strip().startswith(b"WATCHMIC"):
                try:
                    await loop.sock_sendto(sock, f"WATCHMIC_HOST {ip}\n".encode(), addr)
                    self.sig_info.emit("info", f"发现请求来自 {addr[0]}，已回复 {ip}")
                except Exception:
                    pass
        try:
            sock.close()
        except Exception:
            pass

    # ---- 蓝牙音频（RFCOMM）
    async def _bt_audio(self):
        """蓝牙麦克风：走 RFCOMM 独立通道，不占用「递配置」那条。

        手表连上后先发一行 `WMBT <rate> <ch> <bits>\\n`，随后是裸 PCM
        （16bit 小端、单声道）。收到就切 20ms 一帧喂给 Session，
        落盘、电平、虚拟声卡出字的行为和 Wi-Fi 推流完全一致。
        """
        if not hasattr(netshare, "AF_BTH"):
            return
        loop = asyncio.get_running_loop()
        server = None
        for ch in netshare.AUDIO_CHANNELS:
            s = None
            try:
                s = socket.socket(netshare.AF_BTH, socket.SOCK_STREAM,
                                  netshare.BTPROTO_RFCOMM)
                s.bind((netshare.BDADDR_ANY, ch))
                s.listen(2)
                s.setblocking(False)
                server = s
                self.sig_info.emit("info", f"蓝牙麦克风：通道 {ch} 就绪")
                break
            except OSError as e:
                if s is not None:
                    try:
                        s.close()
                    except Exception:
                        pass
                if getattr(e, "winerror", None) == 10048:
                    continue
                self.sig_info.emit("warn", f"蓝牙麦克风通道 {ch} 打不开：{e}")
                return
        if server is None:
            self.sig_info.emit("warn", "蓝牙麦克风：没有可用通道")
            return

        while not self._stop.is_set():
            try:
                conn, _ = await loop.sock_accept(server)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(0.2)
                continue
            try:
                await self._bt_stream(loop, conn)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.sig_info.emit("warn", f"蓝牙麦克风中断：{e}")
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
        try:
            server.close()
        except Exception:
            pass

    async def _bt_stream(self, loop, conn):
        head = b""
        while b"\n" not in head and len(head) < 128:
            chunk = await asyncio.wait_for(loop.sock_recv(conn, 128), timeout=6)
            if not chunk:
                return
            head += chunk
        line, _, rest = head.partition(b"\n")
        if not line.startswith(b"WMBT"):
            return
        rate = 16000
        for part in line.decode("ascii", "ignore").split():
            if part.isdigit() and len(part) >= 4:
                rate = int(part)
                break

        s = Session(("bt", 0), self._router,
                    bool(self.cfg.get("save", True)),
                    self.sig_level.emit,
                    lambda m: self.sig_info.emit("warn", m))
        s.rate = rate
        self.sig_state.emit("streaming")
        self.sig_peer.emit("蓝牙")
        self.sig_info.emit("ok", "蓝牙麦克风已接入")

        seq = 0
        buf = bytearray(rest)
        while not self._stop.is_set():
            try:
                chunk = await asyncio.wait_for(loop.sock_recv(conn, 4096),
                                               timeout=1.0)
                if not chunk:
                    break
                buf.extend(chunk)
            except asyncio.TimeoutError:
                pass
            except Exception:
                break
            while len(buf) >= hr.FRAME_BYTES:
                s.push(seq, bytes(buf[:hr.FRAME_BYTES]))
                seq += 1
                del buf[:hr.FRAME_BYTES]
        if buf:
            s.push(seq, bytes(buf))
        self._finish_session(s)


# ---------------------------------------------------------------- 小部件


class Switch(QWidget):
    """自绘开关，比 QCheckBox 的 indicator 好控制。"""

    toggled = Signal(bool)

    def __init__(self, on: bool = False, parent=None):
        super().__init__(parent)
        self._on = on
        self._t = 1.0 if on else 0.0
        self._target = self._t
        self.setFixedSize(50, 28)
        self.setCursor(Qt.PointingHandCursor)
        self._anim = QTimer(self)
        self._anim.timeout.connect(self._step)
        self._anim.start(16)

    def is_on(self) -> bool:
        return self._on

    def set_on(self, on: bool, emit: bool = False):
        if on == self._on:
            return
        self._on = on
        self._target = 1.0 if on else 0.0
        if emit:
            self.toggled.emit(on)

    def _step(self):
        if abs(self._t - self._target) > 0.01:
            self._t += (self._target - self._t) * 0.35
            self.update()
        elif self._t != self._target:
            self._t = self._target
            self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.set_on(not self._on, emit=True)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        track = QRectF(0, 3, w, h - 6)
        rad = track.height() / 2
        if self._on:
            g = QLinearGradient(track.topLeft(), track.topRight())
            g.setColorAt(0, C_ACCENT_LIGHT)
            g.setColorAt(1, C_ACCENT)
            p.setBrush(g)
        else:
            p.setBrush(QColor("#DCE8E3"))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(track, rad, rad)
        kx = track.left() + rad + (track.width() - rad * 2) * self._t
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QPointF(kx, track.center().y()), rad - 3.5, rad - 3.5)


class Meter(QWidget):
    """环形电平表 + 中心状态字。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(METER_SIZE, METER_SIZE)
        self.level = 0.0
        self.peak = 0.0
        self.state = "idle"
        self.db = -70.0
        self.t0 = time.time()

    def set_level(self, rms: float):
        # 语音场景用对数更像人耳
        db = 20 * math.log10(max(rms, 1e-5))
        self.db = db
        self.peak = max(self.peak * 0.94, db)
        v = max(0.0, min(1.0, (db + 60) / 60))
        self.level += (v - self.level) * (0.55 if v > self.level else 0.12)

    def decay(self):
        self.level *= 0.95
        self.peak -= 0.8
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        cx, cy = w / 2, w / 2
        r = w / 2 - 18
        thick = 10.0
        rect = QRectF(cx - r, cy - r, r * 2, r * 2)
        start, span = 225, -270          # 从左下顺时针扫一圈

        # 底槽
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#E3EEE9"), thick, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(rect, start * 16, span * 16)

        # 值弧
        lv = max(0.0, min(1.0, self.level))
        if lv > 0.005:
            ang = span * lv
            grad = QLinearGradient(0, 0, 0, w)
            grad.setColorAt(0.0, C_ACCENT)
            grad.setColorAt(0.55, C_ACCENT_LIGHT)
            grad.setColorAt(0.8, QColor("#E9B44C"))
            grad.setColorAt(1.0, C_REC)
            p.setPen(QPen(grad, thick, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(rect, start * 16, int(ang * 16))

        # 峰值刻度
        pv = max(0.0, min(1.0, (self.peak + 60) / 60))
        if pv > 0.02:
            a = math.radians(start + span * pv)
            x1 = cx + math.cos(a) * (r - thick / 2 - 2)
            y1 = cy - math.sin(a) * (r - thick / 2 - 2)
            x2 = cx + math.cos(a) * (r + thick / 2 + 2)
            y2 = cy - math.sin(a) * (r + thick / 2 + 2)
            p.setPen(QPen(QColor(63, 175, 142, 130), 1.6, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        # 中心：dB 数字
        p.setPen(C_TEXT if self.state == "streaming" else C_MUTED)
        p.setFont(theme.font(40, QFont.DemiBold, "Segoe UI"))
        p.drawText(QRectF(0, cy - 36, w, 50), Qt.AlignCenter,
                   f"{self.db:.0f}" if self.state == "streaming" else "--")
        p.setFont(theme.font(12))
        p.setPen(C_MUTED)
        p.drawText(QRectF(0, cy + 14, w, 22), Qt.AlignCenter,
                   "dB" if self.state == "streaming" else "待机")


# ---------------------------------------------------------------- 主窗口


class MainWindow(QWidget):
    sig_net = Signal(dict)
    sig_bt = Signal(str)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.dragging = False
        self.drag_off = QPoint()
        self.badge = ("idle", "未启动")
        self.status = "准备就绪"
        self.peer = ""
        self._tray = None
        self._quitting = False

        self.setFixedSize(WIN_W, WIN_H)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("腕麦")
        self.setWindowIcon(app_icon())

        # 电平表
        self.meter = Meter(self)
        self.meter.move(*METER_POS)

        # 输出设备
        self.combo = QComboBox(self)
        self.combo.setGeometry(CARD_PAD, COMBO_Y, CARD_IN - CARD_PAD, COMBO_H)
        self._fill_devices(cfg.get("device") or "")

        # 增益
        self.slider = QSlider(Qt.Horizontal, self)
        self.slider.setGeometry(CARD_PAD, SLIDER_Y, 250, SLIDER_H)
        self.slider.setRange(1, 16)
        self.slider.setValue(int(cfg.get("gain", 8)))
        self.slider.valueChanged.connect(self._on_gain)

        # 开关
        self.sw_save = Switch(bool(cfg.get("save", True)), self)
        self.sw_save.move(CARD_IN - 50, SW1_Y)
        self.sw_save.toggled.connect(lambda v: self._set_cfg("save", v))

        self.sw_ctrl = Switch(bool(cfg.get("control", True)), self)
        self.sw_ctrl.move(CARD_IN - 50, SW2_Y)
        self.sw_ctrl.toggled.connect(lambda v: self._set_cfg("control", v))

        # 开机自启动（在连接卡片第三行右侧）
        self.sw_boot = Switch(autostart.is_enabled(), self)
        self.sw_boot.move(CONN.right() - 20 - 50, ROW_C - 15)
        self.sw_boot.toggled.connect(self._on_boot)

        # 转盘滚轮（第四行）：滑条调一格滚多少，右边开关管「转快时加速」
        self._wheel_sync = False         # 程序改值时置位，别把信号当成用户拖动
        self.sl_wheel = QSlider(Qt.Horizontal, self)
        self.sl_wheel.setGeometry(WHEEL_SL.toRect())
        self.sl_wheel.setRange(SCROLL_STEP_MIN, SCROLL_STEP_MAX)   # 0.2× – 3.0×，1 档 = 0.1×
        self.sl_wheel.setSingleStep(1)
        self.sl_wheel.setPageStep(2)
        self.sl_wheel.setValue(
            self._gain_to_step(cfg.get("scroll_gain", SCROLL_GAIN_DEFAULT)
                               or SCROLL_GAIN_DEFAULT))
        self.sl_wheel.setToolTip("转盘滚一格滚多少：1.0× 约一行，最慢 0.2×，最快 3.0×")
        self.sl_wheel.valueChanged.connect(self._on_wheel_gain)
        self.sl_wheel.sliderReleased.connect(self._commit_wheel_gain)

        self.sw_accel = Switch(bool(cfg.get("scroll_accel", True)), self)
        self.sw_accel.move(WHEEL_SW_X, ROW_D - 14)
        self.sw_accel.setToolTip("开：转得越快每格滚得越多（手快时会忽大忽小）\n"
                                 "关：每格固定，快慢一样")
        self.sw_accel.toggled.connect(self._on_wheel_accel)

        # 连接卡片：右侧那个小按钮，随网络情况变成「复制密码」或「开热点」
        self.act_rect = QRectF(CONN.right() - 20 - 92, ROW_A - 14, 92, 28)
        self.hover_act = False
        self.net = {"ssid": "", "on_wifi": False, "ip": "", "iface": "",
                    "only_wired": False, "wired": False, "virtual": []}
        self.psk = ""
        self.sec = "wpa2"
        self.bt_text = "启动中…"
        self.bt_ok = False
        self.bt_peer_seen = 0.0

        # 蓝牙边路：手表配对过就会连上来要 Wi-Fi 配置
        self.sig_bt.connect(self._on_bt)
        self._profiles = []
        self._profiles_at = 0.0
        self._profiles_busy = False
        self.bt = netshare.BtShare(self._bt_payload, self.sig_bt.emit)
        if cfg.get("bt_share", True):
            self.bt.start()

        self.sig_net.connect(self._on_net)
        self._refresh_net()
        self.net_timer = QTimer(self)
        self.net_timer.timeout.connect(self._refresh_net)
        self.net_timer.start(12000)
        self._profiles_cached()          # 先把 Wi-Fi 清单算起来，别等手表连上才现算

        # 按钮
        self.btn_rect = BTN
        self.hover_btn = False
        self.hover_close = False
        self.hover_min = False
        self.hover_cmd = False
        self._cmdwin = None
        self.setMouseTracking(True)

        self.engine = Engine(cfg)
        self.engine.sig_level.connect(self.meter.set_level)
        self.engine.sig_state.connect(self._on_state)
        self.engine.sig_peer.connect(self._on_peer)
        self.engine.sig_info.connect(self._on_info)

        self.ui_timer = QTimer(self)
        self.ui_timer.timeout.connect(self._repaint)
        self.ui_timer.start(33)

        self._place()

    # ---- 设备
    @staticmethod
    def _pretty(n: str) -> str:
        if n.startswith("CABLE Input"):
            return "CABLE Input · 虚拟麦克风线"
        if n.startswith("CABLE Output"):
            return "CABLE Output"
        return n if len(n) <= 26 else n[:24] + "…"

    def _fill_devices(self, current: str):
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem("（只保存，不播放）", "")
        names = []
        try:
            import sounddevice as sd
            apis = sd.query_hostapis()
            for d in sd.query_devices():
                if d["max_output_channels"] <= 0:
                    continue
                api = apis[d["hostapi"]]["name"]
                if "WASAPI" not in api:          # WASAPI 延迟低、声道老实，别用 MME
                    continue
                n = d["name"]
                if n.startswith("Microsoft") or n in names:
                    continue
                names.append(n)
        except Exception:
            pass
        for n in sorted(names):
            self.combo.addItem(self._pretty(n), n)

        target = current or "CABLE Input"
        best = 0
        for i in range(1, self.combo.count()):
            data = str(self.combo.itemData(i) or "")
            if target.lower() in data.lower():
                best = i
                break
        self.combo.setCurrentIndex(best)
        self.combo.blockSignals(False)
        if not getattr(self, "_dev_bound", False):
            self.combo.currentIndexChanged.connect(self._on_device)
            self._dev_bound = True

    def _on_device(self, _i):
        self._set_cfg("device", self.combo.currentData() or "")

    def _on_gain(self, v):
        self._set_cfg("gain", int(v))

    # ---- 转盘滚轮（连接卡片第四行）
    @staticmethod
    def _gain_to_step(g: float) -> int:
        """0.2×–3.0× 折成滑条的档位（1 档 = 0.1×）。"""
        return max(SCROLL_STEP_MIN, min(SCROLL_STEP_MAX, int(round(float(g) * 10))))

    def _on_wheel_gain(self, v: int):
        """拖动中：立刻让正在跑的接收端换倍率，别等松手。"""
        if self._wheel_sync:
            return
        gain = v / 10.0
        self.engine.set_scroll_live(gain=gain)
        self._sync_wheel_menu(drop_slider=True)
        self.update()
        if not self.sl_wheel.isSliderDown():
            self._commit_wheel_gain()

    def _commit_wheel_gain(self):
        """松手（或键盘微调）才落盘 + 给一句状态，拖动过程中不刷屏。"""
        if self._wheel_sync:
            return
        gain = self.sl_wheel.value() / 10.0
        self.engine.set_scroll(gain=gain)          # 写盘 + 状态栏提示

    def _on_wheel_accel(self, on: bool):
        if self._wheel_sync:
            return
        self.engine.set_scroll(accel=on)
        self._sync_wheel_menu()

    def _set_cfg(self, k, v):
        self.cfg[k] = v
        save_cfg(self.cfg)
        if self.engine.running():
            self.engine.apply(**{k: v})
            self.status = "设置已保存 · 点「重启接收」生效"
            self.update()

    # ---- 网络 / 蓝牙
    def _refresh_net(self):
        """netsh 有点慢，扔后台跑，结果用信号回主线程。"""
        def work():
            try:
                d = netshare.describe()
                psk, sec = "", "wpa2"
                if d.get("ssid"):
                    psk, sec = netshare.wifi_psk(d["ssid"])
                d["psk"] = psk
                d["sec"] = sec
            except Exception as e:
                d = {"ssid": "", "on_wifi": False, "ip": "", "iface": "",
                     "only_wired": False, "psk": "", "sec": "wpa2", "err": str(e)}
            try:
                self.sig_net.emit(d)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True, name="net-probe").start()

    def _on_net(self, d: dict):
        self.net = d
        self.psk = d.get("psk") or ""
        self.sec = d.get("sec") or "wpa2"
        self.update()

    # ---- 连接自检
    def _setup_state(self):
        net = dict(self.net or {})
        bt_ready = bool(self.bt is not None and self.bt.alive())
        peer_seen = (time.time() - float(self.engine.last_data or 0)) < 3600
        return net, bt_ready, peer_seen

    def open_setup(self):
        try:
            dlg = setup_check.SetupDialog(self._setup_state(), self._setup_action, self)
            dlg.exec()
        except Exception as e:
            self.status = f"自检窗口打不开：{e}"
            self.update()
            return
        if not self.cfg.get("setup_done"):
            self.cfg["setup_done"] = True
            save_cfg(self.cfg)

    def _setup_action(self, name, payload):
        if name == "push_bt":
            try:
                if self.bt is None or not self.bt.alive():
                    self.bt = netshare.BtShare(self._bt_payload, self.sig_bt.emit)
                    self.bt.start()
                    time.sleep(0.6)
                self.status = "蓝牙已就绪：在手表上点 设置 → 从蓝牙同步电脑"
            except Exception as e:
                self.status = f"蓝牙启动失败：{e}"
            self.update()
            return None

        if name == "manual_wifi":
            ssid, psk = payload
            nets = [n for n in (self.cfg.get("manual_wifi") or [])
                    if n.get("ssid") != ssid]
            nets.insert(0, {"ssid": ssid, "psk": psk, "sec": "wpa2"})
            self.cfg["manual_wifi"] = nets[:6]
            save_cfg(self.cfg)
            self.status = f"已记住「{ssid}」，手表蓝牙连上来时会收到"
            self.update()
            return None

        if name == "recheck":
            try:
                d = netshare.describe()
                psk, sec = "", "wpa2"
                if d.get("ssid"):
                    psk, sec = netshare.wifi_psk(d["ssid"])
                d["psk"], d["sec"] = psk, sec
                self.net = d
                self.update()
            except Exception:
                pass
            return self._setup_state()

        return None

    def _profiles_cached(self):
        """电脑保存过的 Wi-Fi，缓存 5 分钟。读密码要挨个跑 netsh（一条 0.2 秒），
        而手表那边只等 1.6 秒，所以必须提前在后台算好，不能现场算。"""
        now = time.time()
        if self._profiles and now - self._profiles_at < 300:
            return self._profiles
        if not self._profiles_busy:
            self._profiles_busy = True

            def work():
                try:
                    rows = netshare.wifi_profiles(limit=10)
                except Exception:
                    rows = []
                self._profiles = [r for r in rows if r.get("psk")]
                self._profiles_at = time.time()
                self._profiles_busy = False

            threading.Thread(target=work, name="wifi-profiles", daemon=True).start()
        return self._profiles

    def _bt_payload(self) -> dict:
        """手表连上来时要递过去的东西：Wi-Fi 名、密码、电脑地址。

        电脑走网线时它自己没连 Wi-Fi，「当前 SSID」是空的，光靠它手表永远不知道该连哪个网。
        所以额外带一份 networks：电脑保存过的 Wi-Fi 全给过去，手表一次性加进「网络建议」，
        由系统在扫描到的里面自己挑。只要挑中的那个和电脑网线在同一个路由器后面，
        两边就在同一子网，UDP 直连没问题。
        """
        d = self.net or {}
        ssid = d.get("ssid", "")
        psk, sec = ("", "wpa2")
        if ssid:
            psk, sec = netshare.wifi_psk(ssid)

        nets = []
        if ssid and psk:
            nets.append({"ssid": ssid, "psk": psk, "sec": sec})
        # 用户手动填的排最前：电脑没存过这个 Wi-Fi 时，这是唯一的来源
        for m in (self.cfg.get("manual_wifi") or []):
            if m.get("ssid") and m.get("psk") and m["ssid"] != ssid:
                nets.insert(0, {"ssid": m["ssid"], "psk": m["psk"],
                                "sec": m.get("sec", "wpa2")})
        for p in self._profiles_cached():
            if p["ssid"] == ssid:
                continue
            nets.append(p)

        # 同名去重，先出现的优先
        seen, uniq = set(), []
        for n in nets:
            if not n.get("ssid") or n["ssid"] in seen:
                continue
            seen.add(n["ssid"])
            uniq.append(n)
        nets = uniq

        return {
            "app": "watchmic", "v": 2,
            "ssid": ssid,
            "psk": psk,
            "sec": sec,
            "networks": nets[:12],
            "host": d.get("ip", "") or hr.lan_ip(),
            "port": PORT,
            "pc": os.environ.get("COMPUTERNAME", ""),
        }

    def _on_bt(self, text: str):
        """蓝牙线程发来的一句话。信号排队回主线程再碰控件。"""
        self.bt_ready = self.bt.alive()
        self.bt_text = text.replace("蓝牙：", "")
        if "收到配置" in text:
            self.bt_peer_seen = time.time()
            self.status = "已通过蓝牙把手表的 Wi-Fi 配置好了"
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%H:%M:%S} [bt] {text}\n")
        self.update()

    def _on_boot(self, on: bool):
        ok = autostart.set_enabled(on)
        if not ok:
            self.sw_boot.set_on(not on)
            self.status = "写注册表失败，开机自启动没改成"
        else:
            self.status = "开机自启动已开启，开机后静默驻留托盘" if on else "已取消开机自启动"
        self.update()

    def _act_kind(self) -> str:
        """右侧小按钮当前该干什么。"""
        if self.net.get("on_wifi") and self.psk:
            return "copy"
        if self.net.get("only_wired"):
            return "net"
        return "hotspot"

    def _do_action(self):
        kind = self._act_kind()
        if kind == "copy":
            QApplication.clipboard().setText(self.psk)
            self.status = f"Wi-Fi 密码已复制（{self.net.get('ssid','')}）"
        elif kind == "net":
            netshare.open_settings("network")
            self.status = "已打开网络设置 · 电脑连同一台路由器的话通常已经通了"
        else:
            netshare.open_settings("hotspot")
            self.status = "已打开「移动热点」设置 · 手表连热点就能找到本机"
        self.update()

    # ---- 位置
    def _place(self):
        scr = QApplication.primaryScreen().availableGeometry()
        x, y = self.cfg.get("x"), self.cfg.get("y")
        if x is None or y is None:
            x = scr.center().x() - WIN_W // 2
            y = scr.center().y() - WIN_H // 2 - 40
        x = min(max(x, scr.left()), scr.right() - WIN_W)
        y = min(max(y, scr.top()), scr.bottom() - WIN_H)
        self.move(int(x), int(y))

    def save_pos(self):
        self.cfg["x"], self.cfg["y"] = self.x(), self.y()
        save_cfg(self.cfg)

    # ---- 引擎回调
    def _on_state(self, s: str):
        self.meter.state = s
        if s == "streaming":
            self.badge = ("live", "已连接")
        elif s == "listening":
            self.badge = ("wait", "等待手表")
        else:
            self.badge = ("idle", "已停止")
        self.update()

    def _on_peer(self, ip: str):
        self.peer = ip
        self.update()

    def _on_info(self, kind: str, text: str):
        self.status = text
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%H:%M:%S} [{kind}] {text}\n")
        self.update()

    def _repaint(self):
        if self.meter.state != "streaming":
            self.meter.decay()
        else:
            self.meter.update()
        self.update()

    # ---- 鼠标
    def _hit(self, pos, r: QRectF) -> bool:
        return r.contains(QPointF(pos))

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        pos = e.position()
        if self.btn_rect.contains(pos):
            self._toggle_engine()
            return
        if self.act_rect.contains(pos):
            self._do_action()
            return
        if self._cmd_rect().contains(pos):
            self.open_cmd_manager()
            return
        if self._close_rect().contains(pos):
            self.close()
            return
        if self._min_rect().contains(pos):
            self.hide()
            return
        self.dragging = True
        self.drag_off = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self.dragging and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self.drag_off)
            return
        hb = self.btn_rect.contains(pos)
        hc = self._close_rect().contains(pos)
        hm = self._min_rect().contains(pos)
        ha = self.act_rect.contains(pos)
        hcmd = self._cmd_rect().contains(pos)
        if (hb, hc, hm, ha) != (self.hover_btn, self.hover_close,
                                self.hover_min, self.hover_act):
            self.hover_btn, self.hover_close = hb, hc
            self.hover_min, self.hover_act = hm, ha
            self.setCursor(Qt.PointingHandCursor if (hb or hc or hm or ha)
                           else Qt.ArrowCursor)
            self.update()
        if hcmd != self.hover_cmd:
            self.hover_cmd = hcmd
            self.setCursor(Qt.PointingHandCursor if (hb or hc or hm or ha or hcmd)
                           else Qt.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, e):
        if self.dragging:
            self.dragging = False
            self.save_pos()

    def closeEvent(self, e):
        self.save_pos()
        if self._quitting:
            self.engine.stop()
            e.accept()
            QApplication.quit()
            return
        # 点叉只是收进托盘，接收不中断（手表还在推就得一直听着）
        e.ignore()
        self.hide()
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%H:%M:%S} [info] 窗口收进托盘（引擎继续跑）\n")
        except Exception:
            pass
        if self._tray is not None:
            try:
                self._tray.showMessage("腕麦还在后台接收",
                                       "点托盘图标可以再打开窗口，右键能退出。",
                                       QSystemTrayIcon.Information, 3000)
            except Exception:
                pass

    def quit_app(self):
        self._quitting = True
        self.close()

    def _close_rect(self) -> QRectF:
        return QRectF(WIN_W - 26 - 30, 26, 30, 30)

    def _min_rect(self) -> QRectF:
        return QRectF(WIN_W - 26 - 30 - 36, 26, 30, 30)

    def _cmd_rect(self) -> QRectF:
        """底部状态行右边那个「语音指令 ›」，点了打开管理窗口。"""
        return QRectF(CARD_R - CMD_LINK_W, STATUS_Y - 4, CMD_LINK_W, 26)

    def scroll_values(self):
        """当前滚轮三项设置，滑条和托盘都从这里取初值。"""
        cfg = self.engine.cfg
        return (float(cfg.get("scroll_gain", SCROLL_GAIN_DEFAULT)
                      or SCROLL_GAIN_DEFAULT),
                bool(cfg.get("scroll_accel", True)),
                bool(cfg.get("scroll_invert", False)))

    def _sync_wheel_menu(self, drop_slider: bool = False):
        """托盘菜单和窗口里的滑条/开关是两份状态，改一边得把另一边对回来。

        drop_slider=True 表示这次是滑条自己发起的变化，别再回头改滑条的值
        （会打断正在拖的手）。"""
        gain, accel, invert = self.scroll_values()
        acts = getattr(self, "_wheel_acts", None)
        if acts:
            for a, g in acts["gain"]:
                a.setChecked(abs(g - gain) < 0.05)
            acts["accel"].setChecked(accel)
            acts["invert"].setChecked(invert)
            acts["snap"].setChecked(bool(self.engine.cfg.get("scroll_snap", False)))
        if self._wheel_sync:
            return
        self._wheel_sync = True
        try:
            if not drop_slider:
                self.sl_wheel.setValue(self._gain_to_step(gain))
            self.sw_accel.set_on(accel)
        finally:
            self._wheel_sync = False
        self.update()

    def open_cmd_manager(self):
        """指令管理窗口：同一个窗口只留一个实例，重复点就把它顶到前面。"""
        if self._cmdwin is None:
            self._cmdwin = cmd_ui.CmdManager(
                CMDS_PATH, self.engine.apps_index, ensure_assets(), None)
            self._cmdwin.saved.connect(self._on_cmds_saved)
        self._cmdwin.show()
        self._cmdwin.raise_()
        self._cmdwin.activateWindow()

    def _on_cmds_saved(self, n: int):
        self.engine.reload_commands()
        self.status = f"指令表已更新（{n} 条）"
        self.update()

    # ---- 引擎开关
    def set_voice(self, on: bool):
        """托盘里的语音指令开关：既要存盘，又要立刻作用到正在跑的引擎。"""
        self._set_cfg("voice", bool(on))
        self.engine.set_voice(on)
        self.status = "语音指令已开启" if on else "语音指令已关闭"
        self.update()

    def _toggle_engine(self):
        if self.engine.running():
            self.engine.stop()
            self.status = "已停止接收"
            self.badge = ("idle", "已停止")
        else:
            self.engine.cfg.update({
                "device": self.combo.currentData() or "",
                "gain": int(self.slider.value()),
                "save": self.sw_save.is_on(),
                "control": self.sw_ctrl.is_on(),
            })
            self.engine.start()
            self.status = "正在启动…"
        self.update()

    # ---- 绘制
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)

        body = BODY
        rad = 22.0

        # 外阴影：浅底上阴影要轻，重了就像脏了
        p.setPen(Qt.NoPen)
        for i in (6, 5, 4, 3, 2):
            r = body.adjusted(-i * 0.5, -i * 0.5 + 2, i * 0.5, i * 0.5 + 3)
            p.setBrush(QColor(31, 46, 42, 13 - i * 2))
            p.drawRoundedRect(r, rad + i * 0.5, rad + i * 0.5)

        # 底板：上白下微青的渐变，比纯白柔和
        bg = QLinearGradient(0, body.top(), 0, body.bottom())
        bg.setColorAt(0.0, C_BG_TOP)
        bg.setColorAt(1.0, C_BG_BOT)
        p.setBrush(bg)
        p.drawRoundedRect(body, rad, rad)

        # 右上角一抹淡绿环境光，呼应主题色
        glow = QRadialGradient(QPointF(body.right() - 130, body.top() + 16), 360)
        glow.setColorAt(0.0, QColor(127, 227, 192, 52))
        glow.setColorAt(1.0, QColor(127, 227, 192, 0))
        p.setBrush(glow)
        p.drawRoundedRect(body, rad, rad)

        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(C_ACCENT_EDGE, 1))
        p.drawRoundedRect(body, rad, rad)

        self._paint_header(p)
        self._paint_settings(p)
        self._paint_connect(p)
        self._paint_footer(p)

        # 电平表下面一行小字，左边那栏不至于空着
        p.setPen(C_HINT)
        p.setFont(theme.font(12))
        p.drawText(QRectF(METER_POS[0], METER_POS[1] + METER_SIZE + 4,
                          METER_SIZE, 20),
                   Qt.AlignCenter, "输入电平")

    def _paint_header(self, p: QPainter):
        # logo
        self._logo(p, LOGO)
        p.setPen(C_TEXT)
        p.setFont(theme.font(22, QFont.DemiBold))
        p.drawText(QRectF(LOGO.right() + 13, HEAD_Y, 220, 30),
                   Qt.AlignLeft | Qt.AlignVCenter, "腕麦")
        p.setPen(C_MUTED)
        p.setFont(theme.font(12))
        p.drawText(QRectF(LOGO.right() + 13, HEAD_Y + 32, 260, 20),
                   Qt.AlignLeft | Qt.AlignVCenter, "把手表当麦克风")

        # 状态徽章
        kind, text = self.badge
        if kind == "live":
            dot, bg, fg = C_REC, QColor(253, 236, 234), C_REC_TEXT
        elif kind == "wait":
            dot, bg, fg = C_ACCENT, C_ACCENT_SOFT, C_ACCENT_TEXT
        else:
            dot, bg, fg = QColor("#A9B8B2"), QColor(243, 248, 246), C_MUTED
        label = text + (f" · {self.peer}" if self.peer and kind == "live" else "")
        f2 = theme.font(12)
        fm = QFontMetrics(f2)
        w = max(96, fm.horizontalAdvance(label) + 40)
        r = QRectF(self._min_rect().left() - 18 - w, 28, w, 30)
        p.setPen(QPen(QColor(fg.red(), fg.green(), fg.blue(), 40), 1))
        p.setBrush(bg)
        p.drawRoundedRect(r, 15, 15)
        p.setPen(Qt.NoPen)
        p.setBrush(dot)
        p.drawEllipse(QPointF(r.left() + 15, r.center().y()), 3.6, 3.6)
        p.setPen(fg)
        p.setFont(f2)
        p.drawText(QRectF(r.left() + 25, r.top(), r.width() - 32, r.height()),
                   Qt.AlignLeft | Qt.AlignVCenter, label)

        # 窗口按钮
        for rect, hover, kind_ in ((self._min_rect(), self.hover_min, "min"),
                                   (self._close_rect(), self.hover_close, "close")):
            if hover:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(253, 236, 234) if kind_ == "close"
                           else QColor(243, 248, 246))
                p.drawEllipse(rect)
            col = C_REC_TEXT if (hover and kind_ == "close") else C_MUTED
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(col, 1.6, Qt.SolidLine, Qt.RoundCap))
            c = rect.center()
            if kind_ == "close":
                p.drawLine(QPointF(c.x() - 4.5, c.y() - 4.5), QPointF(c.x() + 4.5, c.y() + 4.5))
                p.drawLine(QPointF(c.x() - 4.5, c.y() + 4.5), QPointF(c.x() + 4.5, c.y() - 4.5))
            else:
                p.drawLine(QPointF(c.x() - 5, c.y() + 4), QPointF(c.x() + 5, c.y() + 4))

    def _logo(self, p: QPainter, r: QRectF):
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0.0, C_ACCENT_LIGHT)
        g.setColorAt(1.0, C_ACCENT_DEEP)
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(r, 9, 9)
        cx, cy = r.center().x(), r.center().y()
        k = r.width() / 31.0
        p.setBrush(C_INK)
        p.drawRoundedRect(QRectF(cx - 3.2 * k, cy - 7 * k, 6.4 * k, 9.4 * k), 3.2 * k, 3.2 * k)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(C_INK, 1.5 * k, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(QRectF(cx - 5.4 * k, cy - 6.2 * k, 10.8 * k, 10.8 * k), 180 * 16, 180 * 16)
        p.drawLine(QPointF(cx, cy + 4.8 * k), QPointF(cx, cy + 7 * k))

    def _paint_settings(self, p: QPainter):
        # 卡片
        card = QRectF(CARD_L, CARD_T, CARD_W, CARD_H)
        p.setPen(QPen(C_LINE, 1))
        p.setBrush(C_CARD)
        p.drawRoundedRect(card, 16, 16)

        lab = theme.font(12)
        val = theme.font(13, QFont.DemiBold)
        hint = theme.font(11.5)

        def label(text, y, sub="", sub_end=CARD_IN, sub_color=C_ACCENT_TEXT):
            p.setPen(C_MUTED)
            p.setFont(lab)
            p.drawText(QRectF(CARD_PAD, y, 170, 22), Qt.AlignLeft | Qt.AlignVCenter, text)
            if sub:
                p.setPen(sub_color)
                p.setFont(val)
                p.drawText(QRectF(CARD_PAD, y, sub_end - CARD_PAD, 22),
                           Qt.AlignRight | Qt.AlignVCenter, sub)

        def note(text, y, end):
            p.setPen(C_HINT)
            p.setFont(hint)
            p.drawText(QRectF(CARD_PAD, y, end - CARD_PAD, 22),
                       Qt.AlignRight | Qt.AlignVCenter, text)

        label("输出设备", ROW0_Y)
        label("音量增益", ROW1_Y, f"×{self.slider.value()}")
        label("保存录音", ROW2_Y)
        note("每段存成 wav", ROW2_Y, CARD_IN - 62)
        label("鼠标键盘", ROW3_Y)
        note("手表触控当鼠标", ROW3_Y, CARD_IN - 62)

        # 分隔线
        p.setPen(QPen(C_LINE_SOFT, 1))
        for yy in (SEP1_Y, SEP2_Y, SEP3_Y):
            p.drawLine(QPointF(CARD_PAD, yy), QPointF(CARD_IN, yy))

    def _paint_connect(self, p: QPainter):
        """连接卡片：电脑怎么联网、蓝牙递送状态、开机自启动、转盘滚轮。"""
        p.setPen(QPen(C_LINE, 1))
        p.setBrush(C_CARD)
        p.drawRoundedRect(CONN, 16, 16)

        # 两条分隔线
        p.setPen(QPen(C_LINE_SOFT, 1))
        for yy in CONN_SEP:
            p.drawLine(QPointF(CONN_L, yy), QPointF(CONN.right() - 20, yy))

        lab = theme.font(12)
        val = theme.font(13)
        small = theme.font(12)

        def label(text, y):
            p.setPen(C_MUTED)
            p.setFont(lab)
            p.drawText(QRectF(CONN_L, y - 11, 94, 22), Qt.AlignLeft | Qt.AlignVCenter, text)

        def value(text, y, x=CONN_V, w=380, color=None, tiny=False):
            p.setPen(color or C_TEXT)
            p.setFont(small if tiny else val)
            fm = QFontMetrics(small if tiny else val)
            p.drawText(QRectF(x, y - 11, w, 22), Qt.AlignLeft | Qt.AlignVCenter,
                       fm.elidedText(text, Qt.ElideRight, w))

        # ---- 第一行：电脑网络
        label("电脑网络", ROW_A)
        net = self.net or {}
        ssid = net.get("ssid") or ""
        ip = net.get("ip") or ""
        if net.get("on_wifi"):
            value(f"Wi-Fi · {ssid}", ROW_A, w=300)
        elif net.get("only_wired"):
            value(f"有线 · {ip}", ROW_A, w=300)
        else:
            value("没联网", ROW_A, w=300, color=C_MUTED)

        # 右侧动作按钮
        kind = self._act_kind()
        text = {"copy": "复制密码", "hotspot": "开热点", "wifi": "开热点",
                "net": "网络设置"}[kind]
        r = self.act_rect
        p.setBrush(C_ACCENT_SOFT if not self.hover_act else QColor("#D6F2E7"))
        p.setPen(QPen(C_ACCENT_EDGE if not self.hover_act else C_ACCENT, 1))
        p.drawRoundedRect(r, 14, 14)
        p.setPen(C_ACCENT_TEXT if kind != "hotspot" else QColor(theme.WARN_TEXT))
        p.setFont(theme.font(11.5, QFont.DemiBold))
        p.drawText(r, Qt.AlignCenter, text)

        # ---- 第二行：蓝牙
        label("蓝牙分享", ROW_B)
        ok = self.bt.alive()
        p.setPen(Qt.NoPen)
        p.setBrush(C_ACCENT if ok else QColor("#B9C7C2"))
        p.drawEllipse(QPointF(CONN_V - 12, ROW_B), 3.0, 3.0)
        value(self.bt_text, ROW_B, color=C_TEXT if ok else C_MUTED)

        # ---- 第三行：开机自启动
        label("开机自启动", ROW_C)
        value("开机后静默驻留托盘", ROW_C, w=CONN.right() - 20 - 62 - CONN_V,
              color=C_MUTED, tiny=True)

        # ---- 第四行：转盘滚轮。滑条在开关前面，滑条本身由 QSlider 自己画
        label("转盘滚轮", ROW_D)
        g = float(self.engine.cfg.get("scroll_gain", SCROLL_GAIN_DEFAULT)
                  or SCROLL_GAIN_DEFAULT)
        p.setPen(C_ACCENT_TEXT)
        p.setFont(theme.font(13, QFont.DemiBold))
        p.drawText(WHEEL_VAL, Qt.AlignRight | Qt.AlignVCenter, f"×{g:.1f}")

        note = "转快时加速" if self.sw_accel.is_on() else "固定步长"
        p.setPen(C_MUTED if self.sw_accel.is_on() else C_HINT)
        p.setFont(theme.font(11.5))
        p.drawText(WHEEL_NOTE, Qt.AlignRight | Qt.AlignVCenter, note)

    def _paint_footer(self, p: QPainter):
        p.setPen(QPen(C_LINE, 1))
        p.drawLine(QPointF(PAD, FOOT_SEP_Y), QPointF(CARD_R, FOOT_SEP_Y))

        ip = (self.net or {}).get("ip") or hr.lan_ip()
        p.setPen(C_TEXT)
        p.setFont(theme.font(21, QFont.DemiBold, theme.MONO_FONT))
        p.drawText(QRectF(PAD, IP_Y, 330, 30), Qt.AlignLeft | Qt.AlignVCenter, ip)

        p.setPen(C_MUTED)
        p.setFont(theme.font(12))
        if (self.net or {}).get("on_wifi"):
            sub = f"UDP {PORT} · 手表连同一个 Wi-Fi"
        elif (self.net or {}).get("only_wired"):
            sub = f"UDP {PORT} · 有线：需和手表同一网段"
        else:
            sub = f"UDP {PORT} · 等待联网"
        p.drawText(QRectF(PAD, SUB_Y, 400, 20), Qt.AlignLeft | Qt.AlignVCenter, sub)

        # 主按钮
        r = self.btn_rect
        run = self.engine.running()
        rad = r.height() / 2

        # 按钮下面一层淡绿光，浅色底上比硬阴影好看
        p.setPen(Qt.NoPen)
        for i in (5, 3):
            p.setBrush(QColor(226, 87, 75, 10) if run else QColor(63, 175, 142, 12))
            p.drawRoundedRect(r.adjusted(-i, -i + 3, i, i + 4), rad + i, rad + i)

        if run:
            gr = QLinearGradient(r.topLeft(), r.bottomRight())
            gr.setColorAt(0.0, QColor("#E86A59"))
            gr.setColorAt(1.0, QColor("#C9473B"))
            p.setPen(Qt.NoPen)
            p.setBrush(gr if self.hover_btn else QColor("#DA5A4C"))
        else:
            gr = QLinearGradient(r.topLeft(), r.bottomRight())
            gr.setColorAt(0.0, C_ACCENT_LIGHT)
            gr.setColorAt(1.0, C_ACCENT)
            p.setPen(Qt.NoPen)
            p.setBrush(gr if self.hover_btn else QColor("#6ED8B8"))
        p.drawRoundedRect(r, rad, rad)

        p.setPen(C_INK if not run else QColor("#FFF6F4"))
        p.setFont(theme.font(15, QFont.DemiBold))
        p.drawText(r, Qt.AlignCenter, "停止接收" if run else "开始接收")

        # 状态行
        avail = self._cmd_rect().left() - 14 - PAD
        p.setPen(C_MUTED)
        p.setFont(theme.font(12))
        txt = p.fontMetrics().elidedText(self.status, Qt.ElideRight, int(avail))
        p.drawText(QRectF(PAD, STATUS_Y, avail, 22), Qt.AlignLeft | Qt.AlignVCenter, txt)

        # 「语音指令 ›」——点开管理窗口，自己加/改/删指令
        r = self._cmd_rect()
        if self.hover_cmd:
            p.setPen(Qt.NoPen)
            p.setBrush(C_ACCENT_SOFT)
            p.drawRoundedRect(r.adjusted(-12, -1, 8, 1), 13, 13)
        p.setFont(theme.font(12.5, QFont.DemiBold if self.hover_cmd else QFont.Normal))
        p.setPen(C_ACCENT_TEXT if self.hover_cmd else C_ACCENT_DEEP)
        p.drawText(r, Qt.AlignRight | Qt.AlignVCenter, "语音指令 ›")


# ---------------------------------------------------------------- 外观

# 控件样式统一放在 theme.py，主窗口和指令窗口共用一份配色
QSS = theme.QSS_APP


def dark_palette():
    """兼容旧调用点：现在返回浅色调色板。"""
    return theme.palette()


# ---------------------------------------------------------------- 图标


ASSETS_DIR = os.path.join(getattr(sys, "_MEIPASS", APP_DIR), "assets")
ARROW_PATH = os.path.join(ASSETS_DIR, "arrow.png")


def ensure_assets() -> str:
    """QSS 画不出形状的小图：下拉框的三角箭头。"""
    os.makedirs(ASSETS_DIR, exist_ok=True)
    if not os.path.exists(ARROW_PATH):
        pm = QPixmap(24, 24)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(C_MUTED)
        path = QPainterPath()
        path.moveTo(6, 10)
        path.lineTo(18, 10)
        path.lineTo(12, 16)
        path.closeSubpath()
        p.drawPath(path)
        p.end()
        pm.save(ARROW_PATH, "PNG")
    return ARROW_PATH.replace("\\", "/")


def app_icon(size: int = 64) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    k = size / 64.0
    g = QLinearGradient(0, 0, size, size)
    g.setColorAt(0, C_ACCENT_LIGHT)
    g.setColorAt(1, C_ACCENT_DEEP)
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    p.drawRoundedRect(QRectF(2 * k, 2 * k, 60 * k, 60 * k), 17 * k, 17 * k)
    p.setBrush(C_INK)
    p.drawRoundedRect(QRectF(26 * k, 14 * k, 12 * k, 18 * k), 6 * k, 6 * k)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(C_INK, 2.6 * k, Qt.SolidLine, Qt.RoundCap))
    p.drawArc(QRectF(21.5 * k, 19.5 * k, 21 * k, 21 * k), 180 * 16, 180 * 16)
    p.drawLine(QPointF(32 * k, 43 * k), QPointF(32 * k, 48 * k))
    p.drawLine(QPointF(27 * k, 48 * k), QPointF(37 * k, 48 * k))
    p.end()
    return QIcon(pm)


# ---------------------------------------------------------------- 入口


_MUTEX = None


def already_running() -> bool:
    global _MUTEX
    try:
        k32 = ctypes.windll.kernel32
        _MUTEX = k32.CreateMutexW(None, False, "Local\\WatchMicReceiverApp")
        return k32.GetLastError() == 183
    except Exception:
        return False


def selftest() -> int:
    """打包后的自检：确认关键依赖都还在、窗口能建出来。

    用途只有一个 —— 打完包跑一次 `腕麦.exe --selftest`。
    上一次「把运行时里用不上的 DLL 删一删」的时候，顺手排掉 cffi，
    结果 sounddevice 和 vosk 一起瘸了，界面上看不出来（只是不播、不识别）。
    有了这一条，打包脚本能当场发现，而不是等用户说「怎么没声音了」。

    结果写到 exe 旁边的 selftest.txt（窗口版没有控制台），返回码 0/1。
    """
    import importlib
    checks = [
        ("Qt 控件", "PySide6.QtWidgets"),
        ("声音输出", "sounddevice"),
        ("语音识别", "vosk"),
        ("按键注入", "pynput.keyboard"),
        ("数值计算", "numpy"),
        ("录音分割", "srt"),          # vosk 的 __init__ 依赖它
    ]
    lines, bad = [], []
    for label, mod in checks:
        try:
            importlib.import_module(mod)
            lines.append(f"[ok]   {label}  {mod}")
        except Exception as e:
            lines.append(f"[FAIL] {label}  {mod}  {e}")
            bad.append(mod)
    # 窗口本身也建一个，验证 Qt 平台插件没被删掉
    try:
        from PySide6.QtWidgets import QApplication as _QA, QWidget as _QW
        app = _QA.instance() or _QA([])
        w = _QW()
        w.resize(80, 60)
        lines.append("[ok]   窗口 " + str(w.size().toTuple()))
        w.deleteLater()
        app.processEvents()
    except Exception as e:
        lines.append(f"[FAIL] 窗口  {e}")
        bad.append("window")

    text = "\n".join(lines) + f"\n结论：{'通过' if not bad else '缺 ' + ', '.join(bad)}\n"
    try:
        with open(os.path.join(APP_DIR, "selftest.txt"), "w", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass
    try:
        print(text)
    except Exception:
        pass
    return 0 if not bad else 1


def _bind_stdout():
    """把 print 引到日志文件。

    打包成 --windowed 之后，`sys.stdout` 有三种状态，而且都不靠谱：
      · None                  —— 显然要接文件；
      · 一个空壳对象          —— write() 不报错，但写进去就没了；
      · 继承了启动者的句柄    —— 双击启动时没有，从终端启动时指向那个终端。
    所以别去"探测能不能写"：空壳的 write 是静默成功的，探不出来。
    frozen 就一律接日志文件，源码运行时才沿用终端。

    这个坑值得记一笔：旧写法（判 `sys.stdout is None or sys.stdout.fileno is None`）
    后半句是死条件（fileno 是方法对象，永远不为 None），前半句在空壳情况下也不成立，
    结果 print 全部蒸发——所有报错信息消失，只剩"点了没反应"，根本没法查。
    """
    if getattr(sys, "frozen", False):
        try:
            sys.stdout = sys.stderr = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
            return
        except Exception:
            pass
    if sys.stdout is not None:
        return
    try:
        sys.stdout = sys.stderr = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    except Exception:
        pass


def main():
    _bind_stdout()

    if "--selftest" in sys.argv:
        sys.exit(selftest())

    if already_running():
        # 再双击一次图标，期望的是「把窗口叫出来」，不是弹个框说已经在跑。
        # 自己不重复启动，只留一个旗子，由正在跑的那个 0.6 秒内发现并显示窗口。
        try:
            open(SHOW_FLAG, "w").close()
        except Exception:
            pass
        return

    qt = QApplication(sys.argv)
    qt.setApplicationName("腕麦")
    qt.setStyle("Fusion")
    qt.setPalette(dark_palette())
    qt.setStyleSheet(QSS.replace("__ARROW__", ensure_assets()))
    # 主窗点叉是"收进托盘"（closeEvent 里 ignore），指令管理窗是独立顶层窗口。
    # 若保持 True，关掉指令窗时 Qt 会认为"最后一个窗口关了"而直接退出程序。
    qt.setQuitOnLastWindowClosed(False)

    cfg = load_cfg()
    win = MainWindow(cfg)

    # 第一次用：把「手表和电脑必须在同一个网里」这件事当面讲清楚，
    # 别让人对着「连不上」三个字猜原因。
    if not cfg.get("setup_done"):
        QTimer.singleShot(1400, win.open_setup)

    tray = QSystemTrayIcon(app_icon(), qt)
    tray.setToolTip("腕麦")
    menu = QMenu()
    a_show = menu.addAction("打开窗口")
    a_show.triggered.connect(lambda: (win.show(), win.raise_(), win.activateWindow()))
    a_toggle = menu.addAction("开始 / 停止接收")
    a_toggle.triggered.connect(win._toggle_engine)
    menu.addSeparator()
    a_setup = menu.addAction("连接自检…")
    a_setup.triggered.connect(win.open_setup)
    a_cmd = menu.addAction("语音指令…")
    a_cmd.triggered.connect(win.open_cmd_manager)
    a_log = menu.addAction("打开日志")
    a_log.triggered.connect(lambda: os.startfile(LOG_PATH) if os.path.exists(LOG_PATH) else None)
    a_out = menu.addAction("打开录音目录")
    a_out.triggered.connect(lambda: os.startfile(OUT_DIR) if os.path.isdir(OUT_DIR) else None)
    menu.addSeparator()
    a_boot = menu.addAction("开机自启动")
    a_boot.setCheckable(True)
    a_boot.setChecked(autostart.is_enabled())
    a_boot.triggered.connect(
        lambda on: (win.sw_boot.set_on(on, emit=True), a_boot.setChecked(on)))

    # 手表右侧转盘当滚轮用。主控制是窗口里的滑条，这里给三档快捷和方向开关
    wheel = menu.addMenu("转盘滚轮")
    grp = QActionGroup(wheel)
    grp.setExclusive(True)
    cur = float(cfg.get("scroll_gain", SCROLL_GAIN_DEFAULT) or SCROLL_GAIN_DEFAULT)
    gain_acts = []
    for name, g in (("慢  ×0.4", 0.4), ("标准  ×1.0（一格一行）", 1.0), ("快  ×2.0", 2.0)):
        a = wheel.addAction(name)
        a.setCheckable(True)
        a.setChecked(abs(cur - g) < 0.05)
        grp.addAction(a)
        a.triggered.connect(lambda _=False, gg=g: (
            win.engine.set_scroll(gain=gg), win._sync_wheel_menu()))
        gain_acts.append((a, g))
    wheel.addSeparator()
    a_acc = wheel.addAction("转快时加速")
    a_acc.setCheckable(True)
    a_acc.setChecked(bool(cfg.get("scroll_accel", True)))
    a_acc.triggered.connect(lambda on: (
        win.engine.set_scroll(accel=on), win._sync_wheel_menu()))
    a_snap = wheel.addAction("整格滚动（个别老程序滚不动才勾）")
    a_snap.setCheckable(True)
    a_snap.setChecked(bool(cfg.get("scroll_snap", False)))
    a_snap.triggered.connect(lambda on: (
        win.engine.set_scroll(snap=on), win._sync_wheel_menu()))
    a_inv = wheel.addAction("反向（转盘方向反了才点）")
    a_inv.setCheckable(True)
    a_inv.setChecked(bool(cfg.get("scroll_invert", False)))
    a_inv.triggered.connect(lambda on: (
        win.engine.set_scroll(invert=on), win._sync_wheel_menu()))
    win._wheel_acts = {"gain": gain_acts, "accel": a_acc, "invert": a_inv,
                       "snap": a_snap}

    menu.addSeparator()
    a_voice = menu.addAction("语音指令")
    a_voice.setCheckable(True)
    a_voice.setChecked(bool(cfg.get("voice", True)))
    a_voice.triggered.connect(win.set_voice)
    a_manage = menu.addAction("管理语音指令…")      # 主入口：自己加/改/删指令
    a_manage.triggered.connect(win.open_cmd_manager)
    a_reload = menu.addAction("重载指令表")
    a_reload.triggered.connect(win.engine.reload_commands)
    a_vlog = menu.addAction("打开识别记录")
    a_vlog.triggered.connect(
        lambda: os.startfile(VOICE_LOG) if os.path.exists(VOICE_LOG) else None)
    # 少数人想直接动文件/看索引，收进二级菜单，别占主菜单地方
    adv = menu.addMenu("高级")
    a_cmds = adv.addAction("用记事本改指令表")
    a_cmds.triggered.connect(lambda: os.startfile(CMDS_PATH))
    a_apps = adv.addAction("重建应用索引")          # 新装了软件、说不开的时候点这个
    a_apps.triggered.connect(win.engine.rebuild_apps)
    a_appsj = adv.addAction("查看应用索引")
    a_appsj.triggered.connect(
        lambda: os.startfile(APPS_PATH) if os.path.exists(APPS_PATH) else None)
    menu.addSeparator()
    a_quit = menu.addAction("退出")
    a_quit.triggered.connect(win.quit_app)
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda r: (win.show(), win.raise_(), win.activateWindow())
        if r == QSystemTrayIcon.Trigger else None)
    tray.show()
    win._tray = tray

    win.show()
    # 开机自启动时不弹窗，直接在托盘里开始接收
    if "--tray" in sys.argv or "-t" in sys.argv:
        QTimer.singleShot(0, win.hide)
    if cfg.get("auto_start", True):
        QTimer.singleShot(350, win._toggle_engine)

    # 用户又双击了一次图标（第二实例只留旗子），把窗口叫到前台
    try:
        os.remove(SHOW_FLAG)
    except OSError:
        pass

    def _check_show_flag():
        if os.path.exists(SHOW_FLAG):
            try:
                os.remove(SHOW_FLAG)
            except OSError:
                pass
            win.show()
            win.raise_()
            win.activateWindow()

    poll = QTimer(qt)
    poll.timeout.connect(_check_show_flag)
    poll.start(600)

    code = qt.exec()
    if win.engine.running():
        win.engine.stop()
    sys.exit(code)


if __name__ == "__main__":
    main()
