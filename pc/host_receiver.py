"""
host_receiver.py — 腕麦电脑端接收器

链路：
  无线（默认）: 手表 → UDP 本机:9000（每包 20ms 带序号）→ 抖动缓冲 → 音频输出
  发现        : 手表 UDP 广播 9001 → 本机应答自己的局域网 IP
  USB  备用   : adb reverse tcp:9000 → 手表推流 127.0.0.1:9000（TCP）

功能：
  1. 把收到的 16kHz/16bit/单声道 PCM 实时写入指定音频输出设备
     （配合 VB-CABLE，即可让任意软件把「手表」选为麦克风）
  2. 同时落盘为 WAV，便于回放核对
  3. 软件增益，补偿手表麦克风偏低的电平
  4. 控制通道：同一 UDP 端口收 WMC1 包，用 pynput 还原成真实的
     光标移动 / 左键 / 退格 / 回车 / 按住 Ctrl+Win（微信输入法语音输入）

用法：
    python host_receiver.py --list-devices
    python host_receiver.py                                   # 只落盘
    python host_receiver.py --out-device "CABLE Input"        # 写入虚拟声卡
    python host_receiver.py --out-device 扬声器 --gain 8       # 本机试听
"""

import argparse
import asyncio
import ctypes
import math
import os
import queue
import socket
import threading
import time
import wave
from datetime import datetime

import numpy as np

AUDIO_PORT = 9000
DISCOVERY_PORT = 9001
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "captures")
OUT_RATE = 48000          # 输出设备采样率兜底值
JITTER_PKTS = 3           # 抖动缓冲深度：3 包 ≈ 60ms，够吸收 Wi-Fi 抖动又不明显增延迟
IDLE_FLUSH = 1.2          # 无线流空闲多久算一段结束（秒）

MAGIC_DATA = b"WMU1"
MAGIC_END = b"WMUE"
MAGIC_CTRL = b"WMC1"
HDR = 12                  # magic4 + seq4 + rate4
CTRL_LEN = 13             # magic4 + seq4 + op1 + dx2 + dy2
FRAME_BYTES = 640         # 20ms @16kHz/16bit

OP_MOVE, OP_LEFT, OP_BACK, OP_ENTER, OP_TALK_ON, OP_TALK_OFF = 1, 2, 3, 4, 5, 6
OP_SCROLL = 7             # 手表右侧转盘 → 鼠标滚轮，a = 格数（正上负下）

# 一格表冠对应多少「滚轮增量」。Windows 的鼠标滚轮以 120 为一个刻度（默认 3 行），
# 一早按 1 整格发，转一格就跳 3 行，多数人嫌快；40 是 1/3 格，正好一行。
# 这个值直接决定手感基准：1.0× 时转一格 ≈ 滚一行，嫌快就往下调（0.2× ≈ 五行一格），
# 嫌慢往上拧（3.0× ≈ 一格一格地滚）。
WHEEL_TICK = 40
WHEEL_NOTCH = 120         # 一个整数刻度，整格模式下攒够这么多才发


def _ts() -> str:
    return time.strftime("%H:%M:%S")


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def write_wav(path: str, pcm: bytes, rate: int = 16000) -> None:
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


def save_pcm(pcm: bytes, rate: int, tag: str = "") -> None:
    if len(pcm) / 2 / rate < 0.05:
        return
    os.makedirs(OUT_DIR, exist_ok=True)
    name = datetime.now().strftime("rec_%Y%m%d_%H%M%S.wav")
    path = os.path.join(OUT_DIR, name)
    write_wav(path, pcm, rate)
    print(f"[{_ts()}] [保存] {path}  ({len(pcm)/2/rate:.2f}s{tag})")


def resample_to(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    """线性插值重采样，语音场景足够，开销极低。"""
    n = x.size
    if n == 0 or src == dst:
        return x.astype(np.int16)
    out_n = int(round(n * dst / src))
    idx = np.arange(out_n, dtype=np.float32) * (src / dst)
    return np.interp(idx, np.arange(n, dtype=np.float32), x).astype(np.int16)


class Remote:
    """把控制包翻译成真实的鼠标/键盘事件。

    手表端已经乘过灵敏度，这里只补一条「速度越快、光标走得越远」的加速曲线：
    慢速微调接近 1:1，快速划动放大到 2 倍多，一次划动就能跨过整块屏幕。
    没有加速度的话，小屏拖动要么太慢够不到边，要么一动就飞出去。
    """

    def __init__(self, accel: bool = True, scroll_gain: float = 1.0,
                 scroll_invert: bool = False, scroll_snap: bool = False):
        from pynput.keyboard import Controller as KeyboardController, Key
        from pynput.mouse import Button, Controller as MouseController

        self._m = MouseController()
        self._k = KeyboardController()
        self._btn = Button
        self._key = Key
        self._accel = accel
        self._lock = threading.Lock()
        self._talking = False
        self._last_seq = {}
        self._ax = 0.0
        self._ay = 0.0
        self._scroll_acc = 0.0
        self._scroll_t = 0.0
        self._scroll_f = 1.0
        self.scroll_gain = max(0.1, min(4.0, float(scroll_gain)))
        self.scroll_invert = bool(scroll_invert)
        # 整格模式：只有极少数老程序不认「不足一格」的增量，攒够 120 才发
        self.scroll_snap = bool(scroll_snap)
        self.moves = 0
        self.clicks = 0
        self.scrolls = 0
        self._dbg = 0

    @property
    def accel(self) -> bool:
        """转得快时是否每格多送一点。关掉就是固定步长，手感最稳。"""
        return self._accel

    @accel.setter
    def accel(self, on: bool) -> None:
        # 关掉时把速度系数复位，否则下一次开起来还会沿用上一段的高倍率
        if not on:
            self._scroll_f = 1.0
        self._accel = bool(on)

    def handle(self, seq: int, op: int, a: int, b: int, peer: str) -> None:
        # 点击类包连发 3 份防丢，只认第一份；MOVE 每包都不同，不做去重。
        # 序号大幅回退说明手表重启、计数器重新开始，这时必须放行，
        # 否则新会话的第一个包之后全被当成重复丢掉（表现为点击完全没反应）。
        last = self._last_seq.get(peer)
        self._last_seq[peer] = seq
        if last is not None and seq <= last and last - seq < 5000:
            return

        if op == OP_MOVE:
            self._move(a, b)
        elif op == OP_LEFT:
            self._m.click(self._btn.left)
            self.clicks += 1
            print(f"[{_ts()}] [控制] 左键单击")
        elif op == OP_BACK:
            # op 3 原来是右键；手表上没有退格键，打错字只能删整句，
            # 于是把这个键让给「退格删除」，右键手势在手表上本来也不常用。
            self._k.tap(self._key.backspace)
            self.clicks += 1
            print(f"[{_ts()}] [控制] 退格删除")
        elif op == OP_ENTER:
            self._k.tap(self._key.enter)
            self.clicks += 1
            print(f"[{_ts()}] [控制] 回车")
        elif op == OP_TALK_ON:
            self.talk_on()
        elif op == OP_TALK_OFF:
            self.talk_off()
        elif op == OP_SCROLL:
            self.scroll(a)

    def _move(self, dx: int, dy: int) -> None:
        if not dx and not dy:
            return
        if self._dbg < 40:
            self._dbg += 1
            print(f"[控制] move dx={dx} dy={dy}")
        f = 1.0
        if self._accel:
            f = 0.6 + min(math.hypot(dx, dy) / 14.0, 1.5)   # 0.6 ~ 2.1
        # 小数留着，否则慢速微调时每帧都被取整成 0，光标会一卡一卡
        self._ax += dx * f
        self._ay += dy * f
        mx, my = int(self._ax), int(self._ay)
        if mx or my:
            self._ax -= mx
            self._ay -= my
            self._m.move(mx, my)
            self.moves += 1

    def scroll(self, n: int) -> None:
        """手表右侧转盘 → 鼠标滚轮。n 是格数，正负表示方向。

        三件事必须在这里做掉，放到手表上做都不合适：

        1. 方向。Android 的 AXIS_SCROLL 正值代表「往下翻」（内容上移，看后面的
           东西），Windows 的 wheel 正值代表「往上翻」，两边天生相反，所以固定
           取反一次。万一某个固件实现反过来，界面上有「滚轮反向」可以一键纠正。
        2. 加速。两根刻度间隔短说明在快转，每格多送一点才追得上长网页；
           间隔长就是在慢转定位，保持 1:1，停在哪一行才准。
        3. 小数。pynput 只吃整数，余量留在累加器里，否则慢转时每包都被截成 0。
        """
        if not n:
            return
        now = time.time()
        gap = now - self._scroll_t if self._scroll_t else 1.0
        self._scroll_t = now
        if self._accel:
            if gap < 0.014:
                f = 2.4
            elif gap < 0.028:
                f = 1.8
            elif gap < 0.050:
                f = 1.35
            else:
                f = 1.0
        else:
            f = 1.0
        self._scroll_f = f

        # Android 正 = 往下翻，Windows 负 = 往下翻，所以固定取反一次
        delta = -n * f * self.scroll_gain * WHEEL_TICK
        if self.scroll_invert:
            delta = -delta

        limit = 20 * WHEEL_NOTCH               # 单包上限，别让一个坏包把页面甩到底
        if self.scroll_snap:
            # 整格模式：攒够一整个刻度才发，给不认小数增量的老程序用
            self._scroll_acc += delta
            k = int(self._scroll_acc / WHEEL_NOTCH)
            if not k:
                return
            self._scroll_acc -= k * WHEEL_NOTCH
            self._wheel(max(-20, min(20, k)) * WHEEL_NOTCH)
        else:
            # 正常模式：直接把增量发出去，Windows 10+ 的滚动区按比例滚，
            # 所以 40（三分之一格）就是滚一行，比整格细三倍
            self._scroll_acc += delta
            k = int(self._scroll_acc)
            if not k:
                return
            self._scroll_acc -= k
            self._wheel(max(-limit, min(limit, k)))
        self.scrolls += 1
        if self.scrolls == 1:                  # 只报第一次，否则滚起来日志会刷屏
            lines = abs(delta) / WHEEL_NOTCH * 3
            print(f"[{_ts()}] [控制] 转盘滚轮已接管"
                  f"（一格 ≈ {lines:.1f} 行，倍率 ×{self.scroll_gain:g}）")

    def _wheel(self, delta: int) -> None:
        """发一次滚轮。delta 以 120 为一整格，可以小于 120（按比例滚）。

        直接用 mouse_event 而不是 pynput：pynput 内部是 int(dy * 120)，
        传 0.333 会先算成 39.96 再截成 39，长期偏慢一点点；这里整数进整数出。"""
        if not delta:
            return
        try:
            ctypes.windll.user32.mouse_event(0x0800, 0, 0, int(delta), 0)
        except Exception:
            self._m.scroll(0, delta / WHEEL_NOTCH)

    @property
    def talking(self) -> bool:
        """是否正按着麦克风说话（此时 Ctrl+Win 是按下的，音频要进输入法）。

        常开监听模式下音频是连续推的，接收端靠这个状态区分
        「这段是给微信输入法打字的」还是「这段是给语音指令识别的」。
        """
        return self._talking

    def talk_on(self) -> None:
        with self._lock:
            if self._talking:
                return
            self._talking = True
            self._k.press(self._key.ctrl)
            self._k.press(self._key.cmd)
        print(f"[{_ts()}] [控制] 说话开始 · 已按住 Ctrl+Win")

    def talk_off(self) -> None:
        with self._lock:
            if not self._talking:
                return
            self._talking = False
            # 先松开 Win 再松 Ctrl，避免系统把 Win 的抬起当成开始菜单
            self._k.release(self._key.cmd)
            self._k.release(self._key.ctrl)
        print(f"[{_ts()}] [控制] 说话结束 · 已释放 Ctrl+Win")

    def erase(self, n: int) -> None:
        """退格 n 次。语音指令命中时用来抹掉微信输入法已经上屏的那半句话。"""
        n = max(0, min(int(n), 60))
        with self._lock:
            for _ in range(n):
                self._k.tap(self._key.backspace)
                time.sleep(0.012)

    def release_all(self) -> None:
        try:
            self.talk_off()
        except Exception:
            pass


class Router:
    """常驻输出流：收到什么写什么，空闲时补静音，保证设备不 underrun。"""

    def __init__(self, device, gain: float = 6.0):
        import sounddevice as sd

        self.sd = sd
        self.gain = float(gain)
        self.q = queue.Queue(maxsize=64)
        dev, ch = self._resolve(device)
        self.channels = ch
        info = sd.query_devices(dev) if dev is not None else sd.query_devices(kind="output")
        self.out_rate = int(info["default_samplerate"] or OUT_RATE)
        self.stream = sd.OutputStream(
            samplerate=self.out_rate, channels=ch, dtype="int16",
            blocksize=int(self.out_rate * 0.05), device=dev)
        self.silence = np.zeros((int(self.out_rate * 0.05), ch), dtype=np.int16)
        self._stop = False
        self._err = False
        self.dev_name = sd.query_devices(dev)["name"] if dev is not None else "默认输出"

    def _resolve(self, name):
        """按名称片段挑设备：优先 WASAPI、优先立体声，避免 MME 多声道怪癖。"""
        if not name:
            return None, 2
        devs = self.sd.query_devices()
        apis = self.sd.query_hostapis()
        cands = []
        for i, d in enumerate(devs):
            if name.lower() in d["name"].lower() and d["max_output_channels"] > 0:
                api = apis[d["hostapi"]]["name"].lower()
                score = 0
                if "wasapi" in api:
                    score += 4
                if d["max_output_channels"] == 2:
                    score += 2
                if "vd" not in d["name"].lower():
                    score += 1
                cands.append((score, i, d))
        if not cands:
            print(f"[输出] 找不到含「{name}」的输出设备，改用默认设备")
            return None, 2
        cands.sort(reverse=True, key=lambda t: t[0])
        _, idx, d = cands[0]
        ch = 2 if d["max_output_channels"] >= 2 else 1
        print(f"[输出] 选中设备 #{idx} {d['name']}"
              f"（{apis[d['hostapi']]['name']}，{ch} 声道）")
        return idx, ch

    def start(self):
        self.stream.start()
        threading.Thread(target=self._pump, daemon=True).start()
        print(f"[输出] 正在写往：{self.dev_name}（{self.out_rate}Hz，增益 ×{self.gain:g}）")

    def _pump(self):
        while not self._stop:
            try:
                block = self.q.get(timeout=0.04)
            except queue.Empty:
                block = self.silence
            try:
                self.stream.write(block)
            except Exception as e:
                if not self._err:
                    self._err = True
                    print(f"\n[输出] 写入失败: {e}")

    def feed(self, pcm: bytes, src_rate: int = 16000):
        if not pcm:
            return
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        if self.gain != 1.0:
            x = np.clip(x * self.gain, -32768, 32767)
        y = resample_to(x.astype(np.int16), src_rate, self.out_rate)
        # PortAudio 要求 (frames, channels) 的二维缓冲
        y = np.repeat(y, self.channels).reshape(-1, self.channels)
        try:
            self.q.put_nowait(y)
        except queue.Full:
            pass  # 宁可丢一帧也不阻塞网络读取

    def close(self):
        self._stop = True
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass


async def udp_responder(ip: str) -> None:
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("0.0.0.0", DISCOVERY_PORT))
    sock.setblocking(False)
    print(f"[发现] UDP {DISCOVERY_PORT} 已监听，应答本机 {ip}")
    while True:
        try:
            data, addr = await loop.sock_recvfrom(sock, 256)
        except Exception:
            await asyncio.sleep(0.2)
            continue
        if data.strip().startswith(b"WATCHMIC"):
            print(f"[发现] {addr[0]} 探测 → 回复 {ip}")
            try:
                await loop.sock_sendto(sock, f"WATCHMIC_HOST {ip}\n".encode(), addr)
            except Exception:
                pass


class UdpSession:
    """一路无线推流的接收状态：乱序重排 + 抖动缓冲 + 落盘。"""

    def __init__(self, addr, router, save):
        self.addr = addr
        self.router = router
        self.save = save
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

    def push(self, seq: int, payload: bytes):
        self.last = time.time()
        if self.next_seq is None:
            self.next_seq = seq
        if seq < self.next_seq:
            return  # 迟到的包，丢弃
        self.pending[seq] = payload
        # 攒够 JITTER_PKTS 才出流；没攒够就等，避免网络抖动直接变成爆音
        if seq - self.next_seq + 1 < JITTER_PKTS:
            return
        # 连着放；遇到空洞就认定丢包直接跳号，否则会永远卡在缺失的序号上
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
        print(f"\r[{_ts()}] [无线] {self.addr[0]} 结束 {dur:.2f}s"
              f"（丢包 {self.lost}）" + " " * 12)
        if self.save and dur >= 0.05:
            save_pcm(bytes(self.pcm), self.rate, "，无线")


async def udp_audio(router, save: bool, remote=None) -> None:
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 512 * 1024)
    sock.bind(("0.0.0.0", AUDIO_PORT))
    sock.setblocking(False)
    print(f"[监听] UDP {AUDIO_PORT} — 无线模式（等手表按住说话）")

    sessions = {}
    while True:
        data = None
        try:
            data, addr = await asyncio.wait_for(loop.sock_recvfrom(sock, 4096), timeout=0.4)
        except asyncio.TimeoutError:
            pass
        except Exception:
            await asyncio.sleep(0.1)

        if data and len(data) >= 9:
            magic = data[:4]

            # 控制包和音频包共用 9000 端口，靠 magic 分流
            if magic == MAGIC_CTRL and len(data) >= CTRL_LEN:
                if remote is not None:
                    try:
                        remote.handle(
                            int.from_bytes(data[4:8], "big", signed=True),
                            data[8],
                            int.from_bytes(data[9:11], "big", signed=True),
                            int.from_bytes(data[11:13], "big", signed=True),
                            addr[0],
                        )
                    except Exception as e:
                        print(f"[控制] 执行失败: {e}")
                continue

            if len(data) < HDR:
                continue
            seq = int.from_bytes(data[4:8], "big", signed=True)
            rate = int.from_bytes(data[8:12], "big", signed=True) or 16000
            key = addr[0]
            if magic == MAGIC_DATA:
                s = sessions.get(key)
                if s is None:
                    s = UdpSession(addr, router, save)
                    s.rate = rate
                    sessions[key] = s
                    print(f"[{_ts()}] [无线] {addr[0]}:{addr[1]} 开始推流 {rate}Hz")
                body = data[HDR:]
                # 前向冗余：包体 2 帧时，前半是 seq-1，后半是 seq。丢一包可由后一包补回
                if len(body) >= FRAME_BYTES * 2:
                    s.push(seq - 1, body[:FRAME_BYTES])
                    s.push(seq, body[FRAME_BYTES:])
                elif body:
                    s.push(seq, body)
                if not s.acked:
                    s.acked = True
                    try:
                        await loop.sock_sendto(sock, b"WMOK", addr)
                    except Exception:
                        pass
            elif magic == MAGIC_END:
                s = sessions.pop(key, None)
                if s is not None:
                    s.finish()

        # 空闲收尾：摘掉长时间没有数据的会话，保证松手/断线都能落盘
        now = time.time()
        for key in list(sessions):
            if now - sessions[key].last > IDLE_FLUSH:
                sessions.pop(key).finish()


async def handle(reader, writer, router, save: bool):
    """USB（adb reverse）通道：TCP + 文本握手。"""
    peer = writer.get_extra_info("peername")
    try:
        header = await asyncio.wait_for(reader.readline(), timeout=8)
    except asyncio.TimeoutError:
        writer.close()
        return
    if not header.startswith(b"RATE"):
        print(f"[握手] {peer} 异常: {header[:40]!r}")
        writer.close()
        return

    rate = 16000
    for part in header.decode("ascii", "ignore").split():
        if part.isdigit() and len(part) >= 4:
            rate = int(part)
            break

    pcm = bytearray()
    t0 = time.time()
    tick = 0.0
    try:
        while True:
            chunk = await reader.read(8192)
            if not chunk:
                break
            pcm.extend(chunk)
            if router is not None:
                router.feed(chunk, rate)
            now = time.time()
            if now - tick > 0.5:
                tick = now
                print(f"\r[USB] {len(pcm)/2/rate:5.1f}s", end="", flush=True)
    except Exception as e:
        print(f"\n[USB] 中断: {e}")
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass

    dur = len(pcm) / 2 / rate
    print(f"\r[USB] 结束 {dur:.2f}s（连接时长 {time.time()-t0:.2f}s）")
    if save:
        save_pcm(bytes(pcm), rate, "，USB")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-device", default=None,
                    help='输出设备名片段，如 "CABLE Input"；不填则只落盘')
    ap.add_argument("--gain", type=float, default=6.0, help="软件增益，默认 6")
    ap.add_argument("--no-save", action="store_true", help="不保存 WAV")
    ap.add_argument("--no-control", action="store_true", help="不接管鼠标键盘，只做麦克风")
    ap.add_argument("--no-accel", action="store_true", help="关闭指针加速曲线")
    ap.add_argument("--scroll-gain", type=float, default=1.0,
                    help="转盘滚轮速度倍率，默认 1.0（0.1~4）；1.0 时转一格约滚一行")
    ap.add_argument("--scroll-snap", action="store_true",
                    help="整格滚动：个别老程序不认小数增量时加这个")
    ap.add_argument("--scroll-invert", action="store_true",
                    help="转盘方向反了就加这个")
    ap.add_argument("--list-devices", action="store_true", help="列出音频设备后退出")
    args = ap.parse_args()

    if args.list_devices:
        import sounddevice as sd
        print(sd.query_devices())
        return

    ip = lan_ip()
    print("=" * 62)
    print(" 腕麦 · 电脑端接收器")
    print(f" 无线（推荐）: 手表自动发现 → {ip}:{AUDIO_PORT} / UDP")
    print(f" USB  备用  : adb reverse tcp:{AUDIO_PORT} tcp:{AUDIO_PORT}")
    print(f" 录音保存    : {OUT_DIR}")
    print("=" * 62)

    router = None
    if args.out_device:
        try:
            router = Router(args.out_device, args.gain)
            router.start()
        except Exception as e:
            print(f"[输出] 初始化失败: {e}（继续只落盘）")
            router = None
    else:
        print("[输出] 未指定输出设备，只保存 WAV")

    remote = None
    if not args.no_control:
        try:
            remote = Remote(accel=not args.no_accel,
                            scroll_gain=args.scroll_gain,
                            scroll_invert=args.scroll_invert,
                            scroll_snap=args.scroll_snap)
            print("[控制] 已接管鼠标键盘：拖动移光标 · 双击左键 · 退格删除 · 回车 · 转盘滚轮 · 按住说话")
        except Exception as e:
            print(f"[控制] 不可用: {e}（仅麦克风）")

    server = await asyncio.start_server(
        lambda r, w: handle(r, w, router, not args.no_save), "0.0.0.0", AUDIO_PORT)
    print(f"[监听] TCP {AUDIO_PORT} — USB 备用通道")
    try:
        await asyncio.gather(
            server.serve_forever(),
            udp_audio(router, not args.no_save, remote),
            udp_responder(ip),
        )
    finally:
        if remote is not None:
            remote.release_all()      # 别把 Ctrl/Win 卡在按下状态
        if router is not None:
            router.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n退出")
