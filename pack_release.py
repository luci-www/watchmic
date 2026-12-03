# -*- coding: utf-8 -*-
"""pack_release.py — 把 exe + _runtime 打成发布压缩包。"""
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "pc")
OUT_DIR = os.path.join(HERE, "release")
os.makedirs(OUT_DIR, exist_ok=True)
OUT = os.path.join(OUT_DIR, "WatchMic-win64-v1.2.zip")

with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
    exe = os.path.join(SRC, "腕麦.exe")
    z.write(exe, "WatchMic/腕麦.exe")
    rt = os.path.join(SRC, "_runtime")
    for dirpath, _dirs, files in os.walk(rt):
        for f in files:
            full = os.path.join(dirpath, f)
            rel = os.path.join("WatchMic", os.path.relpath(full, SRC))
            z.write(full, rel)

print("%s  %.1f MB" % (OUT, os.path.getsize(OUT) / 1048576.0))
