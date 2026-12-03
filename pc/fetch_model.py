# -*- coding: utf-8 -*-
"""fetch_model.py — 下载语音指令用的 Vosk 模型。

听写不依赖它；没有模型只是「小麦 打开记事本」这类指令用不了。
模型约 42 MB，解压后约 60 MB，放在程序目录下的 models/ 里。

    python fetch_model.py

网络慢的话可以手动下载同样的 zip，解压到 models/ 下，效果一样。
"""

from __future__ import annotations

import os
import shutil
import sys
import zipfile

NAME = "vosk-model-small-cn-0.22"
URL = "https://alphacephei.com/vosk/models/%s.zip" % NAME

APP = os.path.dirname(os.path.abspath(__file__))
DEST = os.path.join(APP, "models")
TARGET = os.path.join(DEST, NAME)


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.0f %s" % (n, unit)
        n /= 1024.0
    return "%.0f B" % n


def main() -> int:
    if os.path.isdir(TARGET):
        print("已经装好了：%s" % TARGET)
        return 0

    os.makedirs(DEST, exist_ok=True)
    zip_path = os.path.join(DEST, NAME + ".zip")

    print("下载 %s" % URL)
    print("目标 %s" % zip_path)
    try:
        import urllib.request

        def hook(blocks, block_size, total):
            if total <= 0:
                return
            done = min(blocks * block_size, total)
            pct = done * 100.0 / total
            bar = "#" * int(pct / 2.5)
            sys.stdout.write("\r  %5.1f%%  %-40s %s / %s" % (
                pct, bar, human(done), human(total)))
            sys.stdout.flush()

        urllib.request.urlretrieve(URL, zip_path, hook)
        print()
    except Exception as e:
        print("\n下载失败：%s" % e)
        print("可以手动下载后解压：")
        print("  1. 浏览器打开 %s" % URL)
        print("  2. 解压到 %s" % DEST)
        print("  3. 确认路径是 %s" % TARGET)
        return 1

    print("解压…")
    try:
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(DEST)
    except Exception as e:
        print("解压失败：%s" % e)
        return 1
    finally:
        try:
            os.remove(zip_path)
        except OSError:
            pass

    if not os.path.isdir(TARGET):
        # 有些包会多套一层目录，找找看
        for d in os.listdir(DEST):
            p = os.path.join(DEST, d)
            if os.path.isdir(p) and d.startswith("vosk-model") and d != NAME:
                shutil.move(p, TARGET)
                break

    if os.path.isdir(TARGET):
        print("完成：%s" % TARGET)
        print("重启腕麦后，「小麦 打开记事本」这类指令就能用了。")
        return 0

    print("解压后没找到 %s，请检查 %s 目录结构" % (NAME, DEST))
    return 1


if __name__ == "__main__":
    sys.exit(main())
