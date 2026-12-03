# -*- coding: utf-8 -*-
"""
netshare.py — 腕麦的网络 / 蓝牙小工具（纯标准库，不依赖 Qt）

干三件事：

1. 看清电脑现在是怎么联网的：走 Wi-Fi 还是网线、IP 是多少、哪些是虚拟网卡
   （VMware / VirtualBox 那一堆，选错 IP 手表就永远连不上）。
2. 把当前 Wi-Fi 的 SSID 和明文密码取出来（netsh 的 profile，本机用户权限就够）。
3. 开一条蓝牙 RFCOMM 通道，手表配对连上来之后，把
   「Wi-Fi 名 + 密码 + 电脑 IP」一次性发过去。

协议很简单：一行 JSON，UTF-8，换行结尾；手表回一行 {"ok":1} 表示收下了。

    {"app":"watchmic","v":1,"ssid":"wxt","psk":"...","sec":"wpa3",
     "host":"192.168.20.204","port":9000,"pc":"DESKTOP-XXX"}

为什么要蓝牙：Wi-Fi 是"鸡生蛋"——手表要连上电脑所在的 Wi-Fi 才能收到配置，
可它连不上才需要配置。蓝牙是另一条完全不依赖网络的链路，正好用来递钥匙。
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import threading
import time

AF_BTH = 32                                  # Windows 的 AF_BTH，部分 Python 构建没导出
BDADDR_ANY = "00:00:00:00:00:00"
BTPROTO_RFCOMM = 3

# 手表按同样的顺序试，谁先绑上算谁的。3 被 HFP 占了，绕开。
CHANNELS = (12, 11, 13, 14, 5, 6, 7, 8, 9, 17)

# 蓝牙音频专用通道，和上面的「递配置」通道分开，互不占用。
# 手表端按同样顺序试，先连上的那条就用。
AUDIO_CHANNELS = (15, 16, 18, 19, 20, 21)

# 蓝牙音频收到后转给本机接收端（receiver_app.PORT = 9000），
# 复用它的乱序重排 / 落盘 / 虚拟声卡 / 语音指令那一整套，不另造一遍。
LOCAL_UDP = 9000

NO_WINDOW = 0x08000000


# ---------------------------------------------------------------- 小工具


def _run(args, timeout: float = 6.0) -> str:
    """跑个系统命令。netsh 的输出编码看系统区域设置，这里挨个试一遍。"""
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout,
                           creationflags=NO_WINDOW)
        raw = r.stdout or b""
    except Exception:
        return ""
    for enc in ("utf-8", "gbk", "cp936"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", "replace")


def _kv(text: str):
    """把 `标签   : 值` 的行拆成 (标签, 值)。"""
    for line in text.splitlines():
        m = re.match(r"^\s*(\S.*?)\s+:\s*(.*?)\s*$", line)
        if m:
            yield m.group(1).strip(), m.group(2).strip()


def parse_ip(s: str):
    """'192.168.1.5/24' -> ('192.168.1.5', 24)  也接受 IPv4Address"""
    try:
        ip, _, bits = str(s).partition("/")
        socket.inet_aton(ip)
        return ip, int(bits or 32)
    except Exception:
        return None, 0


def same_subnet(a: str, b: str, bits: int = 24) -> bool:
    try:
        ai, _ = parse_ip(a)
        bi, _ = parse_ip(b)
        if not ai or not bi:
            return False
        mask = (0xFFFFFFFF << (32 - bits)) & 0xFFFFFFFF
        toi = lambda x: int.from_bytes(socket.inet_aton(x), "little")
        return (toi(ai) & mask) == (toi(bi) & mask)
    except Exception:
        return False


# ---------------------------------------------------------------- 网卡


VIRTUAL_HINTS = ("vmware", "virtualbox", "hyper-v", "vethernet", "tap-",
                 "loopback", "docker", "wsl", "npcap", "vpn", "zerotier",
                 "easyconnect", "utun")


def ipv4_list():
    """[{name, ip, bits, virtual}] —— 优先用 psutil，没有就退回系统命令。"""
    rows = []
    try:
        import psutil
        stats = psutil.net_if_stats()
        for name, addrs in psutil.net_if_addrs().items():
            up = stats.get(name)
            if up is not None and not up.isup:
                continue
            for a in addrs:
                if a.family != socket.AF_INET:
                    continue
                ip, bits = parse_ip(a.address)
                if not ip or ip.startswith("127."):
                    continue
                low = name.lower()
                rows.append({
                    "name": name,
                    "ip": ip,
                    "bits": bits or 24,
                    "virtual": any(h in low for h in VIRTUAL_HINTS),
                })
        if rows:
            return rows
    except Exception:
        pass

    # 兜底：GetAdaptersAddresses 太重，这里只拿主 IP
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            rows.append({"name": "默认出口", "ip": ip, "bits": 24, "virtual": False})
    except Exception:
        pass
    return rows


def wifi_connected() -> bool:
    txt = _run(["netsh", "wlan", "show", "interfaces"])
    for k, v in _kv(txt):
        if k.upper() == "SSID" and v and v not in ("--", "—"):
            return True
    return False


def wifi_ssid() -> str:
    txt = _run(["netsh", "wlan", "show", "interfaces"])
    for k, v in _kv(txt):
        if k.upper() == "SSID":
            return v if v not in ("--", "—") else ""
    return ""


def wifi_psk(ssid: str):
    """返回 (明文密码, 'wpa2'|'wpa3')。开放网络密码为空。"""
    if not ssid:
        return "", "wpa2"
    txt = _run(["netsh", "wlan", "show", "profile", "name=" + ssid, "key=clear"])
    psk, sec = "", ""
    for k, v in _kv(txt):
        if k in ("关键内容", "金鑰內容", "Key Content"):
            psk = v
        elif k in ("身份验证", "驗證", "Authentication"):
            if "WPA3" in v.upper():
                sec = "wpa3"
            elif "WPA2" in v.upper() and not sec:
                sec = "wpa2"
    return psk, (sec or "wpa2")


def wifi_profiles(limit: int = 10, with_psk: bool = True):
    """电脑保存过的 Wi-Fi 配置文件（带明文密码）。

    电脑走网线时自己没连 Wi-Fi，也就不知道该让手表连哪个网——这时把保存过的一批
    一起发过去，手表全加成「网络建议」，由系统自己在扫描到的里面挑能连的那个。
    顺序：当前连接的那个排最前（如果确实连着）。
    """
    txt = _run(["netsh", "wlan", "show", "profiles"])
    names = []
    for line in txt.splitlines():
        low = line.lower()
        if ("所有用户配置文件" not in line
                and "所有用户設定檔" not in line
                and "all user profile" not in low):
            continue
        nm = line.split(":", 1)[-1].strip()
        if nm and nm not in names:
            names.append(nm)

    cur = wifi_ssid()
    if cur in names:
        names.remove(cur)
        names.insert(0, cur)

    out = []
    for nm in names[:max(1, limit)]:
        psk, sec = wifi_psk(nm) if with_psk else ("", "wpa2")
        out.append({"ssid": nm, "psk": psk, "sec": sec})
    return out


def network_auth(ssid: str) -> str:
    """给界面显示用：WPA3 个人 / WPA2 个人 / 开放。"""
    txt = _run(["netsh", "wlan", "show", "profile", "name=" + ssid])
    for k, v in _kv(txt):
        if k in ("身份验证", "驗證", "Authentication"):
            return v
    return ""


def describe() -> dict:
    """界面要的一眼信息。"""
    rows = ipv4_list()
    real = [r for r in rows if not r["virtual"]]
    virt = [r for r in rows if r["virtual"]]
    ssid = wifi_ssid()
    on_wifi = bool(ssid)

    # 有线：名字里带 ethernet/以太网/RJ45 的，或者不是虚拟又和 Wi-Fi 不同 IP 的
    wired = [r for r in real if re.search(r"以太|ethernet|eth\b|局域网", r["name"], re.I)]

    # 选一个"手表应该有希望连到"的地址：优先 Wi-Fi 那条真实网卡
    pick = None
    if on_wifi:
        for r in real:
            if re.search(r"wlan|wi-?fi|无线", r["name"], re.I):
                pick = r
                break
    if pick is None and real:
        pick = real[0]

    return {
        "ssid": ssid,
        "on_wifi": on_wifi,
        "wired": bool(wired),
        "ip": pick["ip"] if pick else "",
        "iface": pick["name"] if pick else "",
        "others": [r["ip"] for r in real if pick and r["ip"] != pick["ip"]],
        "virtual": [r["ip"] for r in virt],
        "only_wired": (not on_wifi) and bool(wired or real),
    }


# ---------------------------------------------------------------- 蓝牙


def bt_enabled() -> bool:
    """有没有能用的蓝牙无线电。"""
    try:
        import ctypes
        from ctypes import wintypes as wt

        class FIND_PARAMS(ctypes.Structure):
            _fields_ = [("dwSize", wt.DWORD)]

        bth = ctypes.WinDLL("BluetoothAPIs.dll")
        proto = ctypes.WINFUNCTYPE(wt.HANDLE, ctypes.POINTER(FIND_PARAMS),
                                   ctypes.POINTER(wt.HANDLE))
        find_first = proto(("BluetoothFindFirstRadio", bth))
        close = ctypes.WINFUNCTYPE(wt.BOOL, wt.HANDLE)(("BluetoothFindRadioClose", bth))

        fp = FIND_PARAMS()
        fp.dwSize = ctypes.sizeof(FIND_PARAMS)
        h = wt.HANDLE()
        find = find_first(ctypes.byref(fp), ctypes.byref(h))
        if not find:
            return False
        try:
            close(find)
        except Exception:
            pass
        return True
    except Exception:
        return False


_RADIO_MAC = None


def bt_radio_mac(cached: str = "") -> str:
    """本机蓝牙 MAC。ctypes 那条路在部分驱动上取不到，
    退回蓝牙 PAN 网卡的 MAC（和无线电地址是同一个）。结果会缓存。"""
    global _RADIO_MAC
    if _RADIO_MAC:
        return _RADIO_MAC
    if cached and re.match(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$", cached.upper()):
        _RADIO_MAC = cached.upper()
        return _RADIO_MAC

    ps = ("Get-CimInstance Win32_NetworkAdapter | "
          "Where-Object { $_.PNPDeviceID -like 'BTH*' -and $_.MACAddress } | "
          "Select-Object -First 1 -ExpandProperty MACAddress")
    out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
               timeout=12).strip()
    _RADIO_MAC = out.upper() if re.match(r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$", out) else ""
    return _RADIO_MAC


class BtShare(threading.Thread):
    """蓝牙 RFCOMM 服务端：配对过的手表连上来就把配置递过去。

    Windows 不会替我们发布 SDP 记录，所以对端必须用固定通道号连——
    这正是手表端 createInsecureRfcommSocket(通道) 干的事。
    """

    def __init__(self, payload_fn, on_log=None):
        super().__init__(daemon=True, name="bt-share")
        self.payload_fn = payload_fn        # -> dict
        self.on_log = on_log or (lambda s: None)
        self.channel = 0
        self.mac = ""
        self.sock = None
        self._stop = threading.Event()
        self.sent = 0                       # 成功下发次数
        self.last_peer = ""
        self.last_time = 0.0
        self.error = ""

    # ---- 生命周期
    def run(self):
        self.mac = bt_radio_mac()
        if not self.mac:
            self.error = "没有蓝牙适配器"
            self.on_log("蓝牙：没有可用的适配器")
            return

        for ch in CHANNELS:
            s = None
            try:
                s = socket.socket(AF_BTH, socket.SOCK_STREAM, BTPROTO_RFCOMM)
                s.bind((BDADDR_ANY, ch))
                s.listen(2)
                self.sock = s
                self.channel = ch
                self.on_log(f"蓝牙：通道 {ch} 就绪（{self.mac}）")
                break
            except OSError as e:
                if s is not None:
                    try:
                        s.close()
                    except Exception:
                        pass
                if getattr(e, "winerror", None) == 10048:
                    continue
                self.error = str(e)
                self.on_log(f"蓝牙：通道 {ch} 打不开 {e}")
                return

        if self.sock is None:
            self.error = "通道全被占用"
            self.on_log("蓝牙：所有通道都被占用")
            return

        while not self._stop.is_set():
            try:
                conn, info = self.sock.accept()
            except OSError:
                break                       # stop() 关掉了监听
            except Exception as e:
                self.on_log(f"蓝牙：accept 出错 {e}")
                break
            try:
                self._serve(conn, info)
            except Exception as e:
                self.on_log(f"蓝牙：下发失败 {e}")
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

    def _serve(self, conn, info):
        peer = ""
        try:
            peer = str(info[0]) if isinstance(info, tuple) else str(info)
        except Exception:
            pass

        # 先探一行：手表要推音频就直接进音频模式，否则按老规矩下发配置。
        # 老协议是电脑先开口，所以这里读不到东西也正常，最多白等 0.8 秒。
        head = b""
        try:
            conn.settimeout(0.8)
            while b"\n" not in head and len(head) < 128:
                chunk = conn.recv(128)
                if not chunk:
                    break
                head += chunk
        except socket.timeout:
            pass
        except Exception:
            pass

        if head.startswith(b"WMBT"):
            self._audio(conn, peer, head)
            return

        self.on_log(f"蓝牙：{peer or '有设备'} 连上来了，准备下发")

        payload = dict(self.payload_fn() or {})
        payload.setdefault("app", "watchmic")
        payload.setdefault("v", 1)
        line = json.dumps(payload, ensure_ascii=False) + "\n"

        conn.settimeout(8.0)
        conn.sendall(line.encode("utf-8"))

        reply = b""
        try:
            while b"\n" not in reply and len(reply) < 512:
                chunk = conn.recv(256)
                if not chunk:
                    break
                reply += chunk
        except socket.timeout:
            pass

        ok = b'"ok"' in reply and b"false" not in reply.replace(b" ", b"")
        if ok:
            self.sent += 1
            self.last_peer = peer
            self.last_time = time.time()
            self.on_log(f"蓝牙：手表已收到配置（{payload.get('ssid','')}）")
        else:
            txt = reply.decode("utf-8", "replace").strip()
            self.on_log(f"蓝牙：发出去了但没收到确认（{txt[:60] or '无回包'}）")

    def _audio(self, conn, peer, head):
        """蓝牙麦克风：收到裸 PCM，按 WMU1 协议转给本机 9000。

        这样电脑端不需要第二套音频链路——引擎那边看到的就是「手表在推流」，
        落盘、电平、CABLE 出字、语音指令全都照旧。
        """
        line, _, rest = head.partition(b"\n")
        rate = 16000
        for part in line.decode("ascii", "ignore").split():
            if part.isdigit() and len(part) >= 4:
                rate = int(part)
                break
        frame = int(rate * 0.04) or 640          # 20ms @16bit/mono
        self.on_log(f"蓝牙：{peer or '手表'} 开始用蓝牙麦克风（{rate}Hz）")

        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        seq = 0
        buf = bytearray(rest)
        prev = None
        try:
            conn.settimeout(10.0)
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    continue
                except Exception:
                    break
                if not chunk:
                    break
                buf.extend(chunk)
                while len(buf) >= frame:
                    cur = bytes(buf[:frame])
                    del buf[:frame]
                    body = (prev + cur) if prev is not None else cur
                    pkt = (b"WMU1" + seq.to_bytes(4, "big")
                           + rate.to_bytes(4, "big") + body)
                    try:
                        udp.sendto(pkt, ("127.0.0.1", LOCAL_UDP))
                    except Exception:
                        pass
                    seq += 1
                    prev = cur
            end = b"WMUE" + seq.to_bytes(4, "big") + rate.to_bytes(4, "big")
            for _ in range(3):
                try:
                    udp.sendto(end, ("127.0.0.1", LOCAL_UDP))
                except Exception:
                    pass
        finally:
            try:
                udp.close()
            except Exception:
                pass
            self.on_log(f"蓝牙：蓝牙麦克风结束（{seq * frame / 2.0 / rate:.1f}s）")

    def stop(self):
        self._stop.set()
        s, self.sock = self.sock, None
        if s is not None:
            try:
                s.close()
            except Exception:
                pass

    def alive(self) -> bool:
        return bool(self.sock) and not self._stop.is_set()


# ---------------------------------------------------------------- 打开系统设置


def open_settings(page: str = "wifi"):
    target = {
        "wifi": "ms-settings:network-wifi",
        "hotspot": "ms-settings:network-mobilehotspot",
        "bluetooth": "ms-settings:bluetooth",
        "network": "ms-settings:network",
    }.get(page, "ms-settings:network-wifi")
    try:
        os.startfile(target)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- 自测


if __name__ == "__main__":
    d = describe()
    print("网络：", json.dumps(d, ensure_ascii=False, indent=2))
    if d["ssid"]:
        psk, sec = wifi_psk(d["ssid"])
        print(f"Wi-Fi 密码：{psk!r}  安全类型：{network_auth(d['ssid'])} → {sec}")
    print("蓝牙适配器：", bt_enabled())
    print("本机蓝牙地址：", bt_radio_mac())
