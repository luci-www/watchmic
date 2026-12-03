# -*- coding: utf-8 -*-
"""
autostart.py — 开机自启动（写 HKCU 的 Run 键，不需要管理员）。

只往注册表里写一个值：

    HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run
        WatchMic = "pythonw.exe" "receiver_app.py" --tray

用 pythonw 是为了不带黑框；`--tray` 让窗口不自显，直接躺在托盘里开始收——
开机之后手表按住就能用，不用先把窗口找出来。
"""

from __future__ import annotations

import os
import sys

import winreg

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "WatchMic-腕麦"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(APP_DIR, "receiver_app.py")


def _pythonw() -> str:
    exe = sys.executable or ""
    d, base = os.path.split(exe)
    if base.lower() == "python.exe":
        cand = os.path.join(d, "pythonw.exe")
        if os.path.exists(cand):
            return cand
    return exe


def command() -> str:
    # exe 版直接把自己写进注册表；源码版才需要「pythonw + 脚本」两段
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --tray'
    return f'"{_pythonw()}" "{SCRIPT}" --tray'


def current() -> str:
    """注册表里现在的值，没有就返回空串。"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            v, _ = winreg.QueryValueEx(k, VALUE_NAME)
            return str(v)
    except FileNotFoundError:
        return ""
    except OSError:
        return ""


def is_enabled() -> bool:
    v = current()
    if not v:
        return False
    # 挪过位置（或者从源码版换成了 exe 版）就当没开，免得开机启动一个不存在的路径
    me = sys.executable if getattr(sys, "frozen", False) else SCRIPT
    return me.lower() in v.lower()


def enable() -> bool:
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.SetValueEx(k, VALUE_NAME, 0, winreg.REG_SZ, command())
        return True
    except OSError:
        return False


def disable() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, VALUE_NAME)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def set_enabled(on: bool) -> bool:
    return enable() if on else disable()


if __name__ == "__main__":
    print("当前值：", current() or "（未设置）")
    print("命令行：", command())
    print("状态：", "已开启" if is_enabled() else "未开启")
