# -*- coding: utf-8 -*-
"""voicecmd.py — 语音指令（离线，Vosk 中文小模型）。

链路：按住麦克风说话 → UDP 9000 → 音频照旧进 CABLE（微信输入法打字）
                                  ↘ 同时喂给本模块 → Vosk 识别 → 出现「腕麦 …」→ 执行

关键点：一开始的判断是「说腕麦」就不该在输入框里留字。做法是识别到唤醒词后
让接收端松开 Ctrl+Win（输入法把这句话提交上屏），再按识别出的字数逐字退格。
这样用户按住麦克风说「小麦 打开哔哩哔哩」，结果是浏览器打开 B 站、输入框干净，
而不是打出一句「万麦打开哔哩哔哩」。

指令表在 commands.json，随时改、改完点托盘「重载指令表」即可，不用重启。
识别到的每一句都写进 voice_log.txt，识别不准的时候拿它调词。
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import threading
import time

import apps as appindex

MODEL_NAME = "vosk-model-small-cn-0.22"

# 唤醒词。Vosk 小模型常把「腕麦」听成同音字，索性都收进来。
# 「腕麦」这种词本身不常用，听错成同音字（腕卖/腕脉）几乎只可能是用户在喊它，算「强唤醒」。
WAKES = ("小麦", "晓麦", "筱麦", "校卖")

# 唤醒词从「腕麦」改成「小麦」：Vosk 对这两个常见字的识别比「腕麦」稳得多，
# 后者几乎每次都被听成「外卖」。
#
# 但「小卖 / 小迈 / 小脉」本身是日常词（小卖部、小迈步…），设成强唤醒的话，
# 随口一句「去楼下小卖部」就会触发唤醒并把输入框里的字删掉。
# 所以它们只当「弱唤醒」：后面必须紧跟一条能认出来的指令才动作，否则当普通说话处理。
WEAK_WAKES = ("小卖", "小迈", "小脉", "小埋")

# 唤醒词单独成句时，后续指令的有效时间窗
WAKE_WINDOW = 2.2
# 同一条指令的最短执行间隔，防止模型把一句话抖出两遍
COOLDOWN = 1.2

DEFAULT_COMMANDS = {
    "version": 2,
    "wake": list(WAKES),
    "commands": [
        # 打开类一律走 app：在本机装的软件里找，找不到就明说没装，不开网页。
        {"name": "打开微信", "say": ["打开微信", "微信"],
         "do": {"type": "app", "target": "微信"}},
        {"name": "打开哔哩哔哩", "say": ["打开哔哩哔哩", "哔哩哔哩", "打开b站", "b站", "bilibili"],
         "do": {"type": "app", "target": "哔哩哔哩"}},
        {"name": "打开浏览器", "say": ["打开浏览器", "浏览器", "打开网页"],
         "do": {"type": "app", "target": "浏览器"}},
        {"name": "打开音乐", "say": ["打开音乐", "放首歌", "听歌"],
         "do": {"type": "app", "target": "音乐"}},
        {"name": "打开百度网盘", "say": ["打开百度网盘", "打开网盘", "网盘"],
         "do": {"type": "app", "target": "网盘"}},
        {"name": "打开资源管理器", "say": ["打开资源管理器", "打开文件管理器", "打开我的电脑", "资源管理器"],
         "do": {"type": "run", "target": "explorer.exe"}},
        {"name": "打开记事本", "say": ["打开记事本", "记事本"],
         "do": {"type": "run", "target": "notepad.exe"}},
        {"name": "打开计算器", "say": ["打开计算器", "计算器"],
         "do": {"type": "run", "target": "calc.exe"}},
        {"name": "打开任务管理器", "say": ["打开任务管理器", "任务管理器"],
         "do": {"type": "run", "target": "taskmgr.exe"}},
        {"name": "打开设置", "say": ["打开设置", "系统设置"],
         "do": {"type": "open", "target": "ms-settings:"}},
        {"name": "打开终端", "say": ["打开终端", "打开命令行", "打开控制台"],
         "do": {"type": "run", "target": "wt.exe"}},
        {"name": "回到桌面", "say": ["回到桌面", "显示桌面", "最小化全部"], "do": {"type": "hotkey", "target": "win+d"}},
        {"name": "锁屏", "say": ["锁屏", "锁定电脑", "锁屏吧"], "do": {"type": "hotkey", "target": "win+l"}},
        {"name": "截屏", "say": ["截屏", "截图", "屏幕截图"], "do": {"type": "hotkey", "target": "win+shift+s"}},
        {"name": "任务视图", "say": ["任务视图", "所有窗口"], "do": {"type": "hotkey", "target": "win+tab"}},
        {"name": "切换窗口", "say": ["切换窗口", "下一个窗口"], "do": {"type": "hotkey", "target": "alt+tab"}},
        {"name": "复制", "say": ["复制", "复制一下"], "do": {"type": "hotkey", "target": "ctrl+c"}},
        {"name": "粘贴", "say": ["粘贴", "粘贴一下"], "do": {"type": "hotkey", "target": "ctrl+v"}},
        {"name": "保存", "say": ["保存", "保存一下"], "do": {"type": "hotkey", "target": "ctrl+s"}},
        {"name": "撤销", "say": ["撤销", "撤销一下", "回退"], "do": {"type": "hotkey", "target": "ctrl+z"}},
        {"name": "全选", "say": ["全选", "全部选中"], "do": {"type": "hotkey", "target": "ctrl+a"}},
        {"name": "播放暂停", "say": ["播放暂停", "暂停", "继续播放", "播放"],
         "do": {"type": "media", "target": "play_pause"}},
        {"name": "下一首", "say": ["下一首", "下一曲", "切歌"], "do": {"type": "media", "target": "next"}},
        {"name": "上一首", "say": ["上一首", "上一曲"], "do": {"type": "media", "target": "previous"}},
        {"name": "静音", "say": ["静音", "关闭声音", "别出声"], "do": {"type": "media", "target": "mute"}},
        {"name": "音量加", "say": ["音量加", "大声点", "声音大一点", "调大音量"],
         "do": {"type": "media", "target": "volume_up", "times": 4}},
        {"name": "音量减", "say": ["音量减", "小声点", "声音小一点", "调小音量"],
         "do": {"type": "media", "target": "volume_down", "times": 4}},
    ],
}

_MEDIA = {
    "play_pause": "media_play_pause",
    "next": "media_next",
    "previous": "media_previous",
    "mute": "media_volume_mute",
    "volume_up": "media_volume_up",
    "volume_down": "media_volume_down",
}

_PUNCT = re.compile(r"[\s,，。！？!?、：:；;“”\"'（）()《》…—\-]+")

# 「打开 XX」这种万能句式：命令表里没写死也能开，靠应用索引去认
_OPEN_VERB = re.compile(r"^(?:帮我|给我|麻烦|请|我要)?(?:打开|启动|运行|开启|开一下|开开|开)(.+)$")


def norm(text: str) -> str:
    """去掉空格标点、全角转半角、统一大写，方便做包含匹配。"""
    t = text or ""
    t = t.replace("　", " ")
    out = []
    for ch in t:
        o = ord(ch)
        if o == 0x3000:
            ch = " "
        elif 0xFF01 <= o <= 0xFF5E:          # 全角 ASCII
            ch = chr(o - 0xFEE0)
        out.append(ch)
    t = "".join(out).lower()
    return _PUNCT.sub("", t)


def charlen(text: str) -> int:
    """数一句话里"看得见的字符"个数——退格次数按这个来。"""
    return sum(1 for ch in (text or "") if not ch.isspace())


class Executor:
    """把指令翻译成真实动作。pynput 延迟导入，没装也不影响主功能。"""

    def __init__(self, app_idx=None):
        self._k = None
        self._lock = threading.Lock()
        self.apps = app_idx

    def _keyboard(self):
        if self._k is None:
            from pynput.keyboard import Controller, Key
            self._k = (Controller(), Key)
        return self._k

    def run(self, act: dict) -> str:
        kind = (act or {}).get("type", "")
        target = (act or {}).get("target", "")
        times = int((act or {}).get("times", 1) or 1)
        if kind == "app":
            # 打开本机装的软件。target 是人话名字，例如「微信」「哔哩哔哩」。
            idx = self.apps
            if idx is None:
                raise RuntimeError("应用索引没初始化，重启一下腕麦")
            return idx.open_name(target)
        if kind == "open":
            # shell 协议/文件夹/网址仍然走这里（ms-settings: 之类）
            os.startfile(target)
            return target
        if kind == "run":
            # shell=True 才能用 PATH 找 notepad/calc 这类，CREATE_NO_WINDOW 防止闪一个黑框
            subprocess.Popen(target, shell=True, creationflags=0x08000000)
            return target
        if kind == "hotkey":
            self._hotkey(target)
            return target
        if kind == "media":
            key_name = _MEDIA.get(target)
            if not key_name:
                raise ValueError(f"不认识的媒体键 {target}")
            kb, Key = self._keyboard()
            key = getattr(Key, key_name)
            for _ in range(times):
                kb.tap(key)
                time.sleep(0.03)
            return target
        raise ValueError(f"不认识的指令类型 {kind}")

    def launch_entry(self, entry: dict) -> str:
        """已经查好的索引条目，直接启动。单独抽出来是为了测试能把它换掉。"""
        if self.apps is None:
            raise RuntimeError("应用索引没初始化，重启一下腕麦")
        return self.apps.launch(entry)

    def _hotkey(self, combo: str):
        kb, Key = self._keyboard()
        parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
        if not parts:
            return
        mods = []
        for p in parts[:-1]:
            k = {"ctrl": "ctrl", "control": "ctrl", "alt": "alt", "shift": "shift",
                 "win": "cmd", "cmd": "cmd"}.get(p)
            if k:
                mods.append(getattr(Key, k))
        tap_key = parts[-1]
        for m in mods:
            kb.press(m)
        try:
            if len(tap_key) == 1:
                kb.press(tap_key)
                kb.release(tap_key)
            else:
                special = {"enter": "enter", "esc": "esc", "escape": "esc", "tab": "tab",
                           "space": "space", "delete": "delete", "backspace": "backspace"}
                kb.tap(getattr(Key, special.get(tap_key, tap_key)))
        finally:
            for m in reversed(mods):
                kb.release(m)


class CommandBook:
    def __init__(self, path: str):
        self.path = path
        self.wakes = list(WAKES)
        self.weak = tuple(WEAK_WAKES)
        self.items = []
        self.reload()

    def reload(self):
        data = None
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = None
        if not data:
            data = DEFAULT_COMMANDS
            try:
                with open(self.path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
            except OSError:
                pass
        base = list(data.get("wake") or WAKES)
        for w in WEAK_WAKES:                     # 弱唤醒词永远带上，别靠 json 维护
            if w not in base:
                base.append(w)
        self.wakes = tuple(base)
        items = []
        for c in data.get("commands", []):
            says = [norm(s) for s in (c.get("say") or [c.get("name", "")]) if s]
            says = [s for s in says if s]
            if says:
                items.append((max(len(s) for s in says), says, c))
        items.sort(key=lambda x: -x[0])          # 长词优先，避免「b站」抢掉「打开b站」
        self.items = items

    def strip_wake(self, text: str):
        """返回 (是否命中, 去掉唤醒词后的文本, 命中的那个词)。强唤醒词优先。"""
        best = None
        for w in self.wakes:
            i = text.find(norm(w))
            if i < 0:
                continue
            cand = (0 if w not in self.weak else 1, i, w)
            if best is None or cand < best:
                best = cand
        if best is None:
            return False, text, ""
        w = best[2]
        i = text.find(norm(w))
        return True, text[:i] + text[i + len(norm(w)):], w

    def match(self, text: str):
        t = norm(text)
        if not t:
            return None
        for _, says, cmd in self.items:
            for s in says:
                if s in t:
                    return cmd
        return None


class VoiceEngine:
    """识别线程。feed() 是热路径，只做入队；识别到唤醒词后再交给执行线程。"""

    def __init__(self, model_dirs, book: CommandBook, log_path: str, on_event,
                 on_wake=None, app_index=None):
        self._q: queue.Queue = queue.Queue(maxsize=80)
        self._book = book
        self._log_path = log_path
        self._on_event = on_event            # on_event(kind, text)  kind: ready/err/heard/exec/live
        self._on_wake = on_wake              # on_wake(n_chars)  清掉输入法刚打出来的字
        self._app = app_index                # apps.AppIndex，负责「打开 XX」开真软件
        self._stop = False
        self._model_dirs = model_dirs
        self._recent_exec = {}
        self._wake_at = 0.0
        self._ready = False
        self._reset = False
        self._dropped = 0
        self._acts = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="voice-asr", daemon=True)
        self._thread.start()
        self._worker = threading.Thread(target=self._act_loop, name="voice-exec", daemon=True)
        self._worker.start()

    # ---- 外部调用
    def feed(self, pcm: bytes):
        if not self._ready:
            return
        try:
            self._q.put_nowait(pcm)
        except queue.Full:
            self._dropped += 1

    def start_utterance(self):
        """每按一次麦克风调一次：丢掉上一次残留的音频和识别缓冲。

        队列必须在这里（调用方线程）就清掉。若留给识别线程去清，它可能是
        "被新音频唤醒 → 发现 _reset → 把刚进来的整句一起丢了"，等于永远听不见。
        """
        self._reset = True
        self._drain()
        self._wake_at = 0.0

    def end_utterance(self):
        """松手：让模型别再等静音，立刻把最后半句吐出来。"""
        try:
            self._q.put_nowait(b"")
        except queue.Full:
            pass

    def close(self):
        self._stop = True
        try:
            self._acts.put_nowait(None)
        except queue.Full:
            pass

    def reload_commands(self) -> int:
        self._book.reload()
        return len(self._book.items)

    # ---- 内部
    def _log(self, line: str):
        try:
            with open(self._log_path, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%m-%d %H:%M:%S')} {line}\n")
        except OSError:
            pass

    def _find_model(self):
        for d in self._model_dirs:
            for name in (MODEL_NAME, ""):
                p = os.path.join(d, name) if name else d
                if os.path.isdir(p) and os.path.exists(os.path.join(p, "am")):
                    return p
        return None

    def _run(self):
        try:
            from vosk import Model, KaldiRecognizer, SetLogLevel
            SetLogLevel(-1)
        except Exception as e:
            self._on_event("err", f"没有 vosk（{e}），语音指令不可用")
            return
        path = self._find_model()
        if not path:
            self._on_event("err", f"没找到语音模型 {MODEL_NAME}，语音指令不可用")
            return
        t0 = time.time()
        try:
            model = Model(path)
            rec = KaldiRecognizer(model, 16000)
            rec.SetWords(False)
        except Exception as e:
            self._on_event("err", f"语音模型加载失败：{e}")
            return
        self._ready = True
        self._on_event("ready", "语音指令就绪 · 按住麦克风说「小麦 打开微信」")
        exe = Executor(self._app)
        if self._app is not None:
            # 第一次跑要扫开始菜单（约 1 秒），放在这个线程里做，别卡住音频。
            try:
                n = self._app.ensure()
                self._log(f"[索引] 应用索引就绪 {n} 条")
            except Exception as e:
                self._log(f"[索引] 建索引失败 {e}")
        while not self._stop:
            if self._reset:
                self._reset = False
                try:
                    rec.Reset()
                except Exception:
                    pass
            try:
                pcm = self._q.get(timeout=0.8)
            except queue.Empty:
                continue
            if not pcm:
                # 松手那一刻：不等静音判句，直接把尾巴成句，减少"说完没反应"的概率
                try:
                    tail = json.loads(rec.FinalResult()) or {}
                    self._handle(tail.get("text", ""), exe)
                except Exception:
                    pass
                continue
            try:
                if not rec.AcceptWaveform(pcm):
                    continue
                text = (json.loads(rec.Result()) or {}).get("text", "")
            except Exception as e:
                self._log(f"[识别异常] {e}")
                continue
            self._handle(text, exe)

    def _drain(self):
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                return

    def _act_loop(self):
        """清理输入框和执行指令都放这一个线程里排队，保证"先删字、再动作"。"""
        while True:
            item = self._acts.get()
            if item is None:
                return
            n_back, fn, name, raw = item
            if self._on_wake is not None:
                try:
                    self._on_wake(n_back)
                except Exception as e:
                    self._log(f"[清理失败] {e}")
            if fn is None:
                continue
            try:
                detail = fn()
                self._log(f"[执行] {raw} -> {name} ({detail})")
                self._on_event("exec", f"已执行 · {name}")
            except Exception as e:
                self._log(f"[执行失败] {raw} -> {name}: {e}")
                self._on_event("err", f"{name} 执行失败：{e}")

    def _handle(self, raw: str, exe: Executor):
        text = norm(raw)
        if not text:
            return
        hit, rest, word = self._book.strip_wake(text)
        weak = bool(word) and word in self._book.weak
        now = time.time()

        # 命中唤醒词 → 这句话输入法多半已经打出来了，退格次数按字数算（+2 余量）
        n_back = charlen(raw) + 2 if hit else charlen(raw)

        if not hit and now - self._wake_at > WAKE_WINDOW:
            self._log(f"[忽略] {raw}")
            return
        if hit:
            self._wake_at = now

        cmd = self._book.match(rest if hit else text)

        # 命令表里没有？那就当「打开 XX」处理——直接在应用索引里找真软件。
        # 这条路让用户不必为每个软件手写一条指令。
        if not cmd and hit and rest and self._app is not None:
            m = _OPEN_VERB.match(rest)
            who = norm(m.group(1)) if m else norm(rest)
            if who:
                e = self._app.find(who)
                if e is not None:
                    name = f"打开{e.get('name') or who}"
                    if now - self._recent_exec.get(name, 0) >= COOLDOWN:
                        self._recent_exec[name] = now
                        # 直接拿找到的那条去启动，别按名字再查一遍（同名 exe 不止一个）
                        self._acts.put((n_back, lambda ent=e: exe.launch_entry(ent), name, raw))
                    return
                if m:
                    # 明确说了「打开 X」但电脑上没有：清掉输入框，并告诉用户没装
                    self._log(f"[无此应用] {raw} -> {who}")
                    self._acts.put((n_back, None, "", raw))
                    self._on_event("err", f"电脑上没装「{who}」")
                    return

        if not cmd:
            if hit and not rest and not weak:
                # 只说了「腕麦」：清干净输入框，等接下来那句（2.2 秒窗口内）
                self._log(f"[唤醒] {raw}")
                self._on_event("heard", f"听到唤醒词：{raw}")
                self._acts.put((n_back, None, "", raw))
            else:
                # 弱唤醒（外卖之类）或带着别的话：当普通说话，绝不动输入框
                self._log(f"[未命中] {raw}")
                if not weak:
                    self._on_event("heard", f"没听懂：{raw}")
            return

        name = cmd.get("name", "?")
        if now - self._recent_exec.get(name, 0) < COOLDOWN:
            return
        self._recent_exec[name] = now
        self._acts.put((n_back, lambda: exe.run(cmd.get("do") or {}), name, raw))
