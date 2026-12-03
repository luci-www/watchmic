# -*- coding: utf-8 -*-
"""apps.py — 本机应用索引：让「打开 XX」真的打开电脑上装的软件，而不是开个网页。

两个来源：
1. Get-StartApps（PowerShell）—— 开始菜单里的一切项，含 UWP / Store 应用。
   拿到的是 AppID，统一用 `explorer.exe shell:AppsFolder\\<AppID>` 启动，
   比自己去解 .lnk 稳得多。
2. Program Files / Program Files (x86) / %LOCALAPPDATA%\\Programs 浅扫 .exe ——
   兜住那些没建开始菜单快捷方式的软件，直接 Popen。

索引落成 apps.json，就在 exe 旁边，随时能看能改；托盘「重建应用索引」重扫。
语音侧只认名字：说「打开微信」→ 找到 → 启动，找不到就明确说没装，绝不再开网页。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

CREATE_NO_WINDOW = 0x08000000

# 用户在界面里自己挑的目标可能长这样
_LAUNCHABLE = (".exe", ".bat", ".cmd", ".lnk", ".com")

# 这些不是用户会用语音去"打开"的东西：卸载器、帮助文档、官网链接之类
_BAD_WORDS = (
    "卸载", "uninstall", "readme", "说明", "帮助", "官网", "网站", "faq",
    "release notes", "更新日志", "许可", "license", "manual", "文档",
    "install additional", "uninstall", "修复", "repair", "配置工具",
)

# 扫目录时明显不是给人用的 exe
_BAD_EXE = (
    "unins", "uninstall", "setup", "update", "updater", "helper", "crash",
    "report", "installer", "install", "vc_redist", "dxsetup", "elevate",
    "repair", "register", "launcher_update", "regdll", "regpackage",
    "amsiman", "arkview", "web32", "dllhost", "rundll", "logging",
)

_SKIP_DIRS = (
    "windows", "windowsapps", "windows defender", "windows defender advanced threat protection",
    "windows mail", "windows media player", "windows nt", "windows photo viewer",
    "windows sidebar", "windowspowershell", "common files", "reference assemblies",
    "msbuild", "microsoft.net", "microsoft office", "microsoft visual studio",
    "internet explorer", "uninstall information", "modifiablewindowsapps",
    "nodejs", "git", "python313", "tencent", "desktop.ini", "vb",
)

# 口语 → 索引里的正式名。只放那些"用户肯定会那么说"的。
_ALIAS = {
    "b站": "哔哩哔哩", "bilibili": "哔哩哔哩", "哔哩": "哔哩哔哩", "小破站": "哔哩哔哩",
    "qq": "QQ", "扣扣": "QQ",
    "微信": "微信", "威信": "微信", "weixin": "微信",
    "wps": "WPS Office", "金山": "WPS Office",
    "音乐": "汽水音乐", "q音": "汽水音乐", "听歌": "汽水音乐",
    "网盘": "百度网盘", "百度": "百度网盘",
    "下载": "迅雷", "迅雷": "迅雷",
    "浏览器": "Google Chrome", "谷歌": "Google Chrome", "chrome": "Google Chrome",
    "edge": "Microsoft Edge", "火狐": "Firefox", "firefox": "Firefox",
    "vscode": "Visual Studio Code", "vs code": "Visual Studio Code", "代码": "Visual Studio Code",
    "解压": "Bandizip", "压缩": "Bandizip", "bandizip": "Bandizip",
    "火绒": "火绒安全软件", "杀毒": "火绒安全软件",
    "远程": "UU远程", "uu": "UU远程",
    "steam": "Watt Toolkit", "加速器": "Watt Toolkit", "watt": "Watt Toolkit",
    "虚拟机": "VMware Workstation Pro", "vmware": "VMware Workstation Pro",
    "开发者工具": "微信开发者工具", "小程序": "微信开发者工具",
    "github": "GitHub Desktop",
    "商店": "Microsoft Store", "应用商店": "Microsoft Store",
}

_PUNCT = re.compile(r"[\s,，。！？!?、：:；;“”\"'（）()《》…—\-]+")
_VERB = re.compile(r"^(?:帮我|给我|麻烦)?(?:打开|启动|运行|开启|开一下|开开)(.+)$")

EXE_ROOTS = (
    os.path.expandvars(r"%ProgramFiles%"),
    os.path.expandvars(r"%ProgramFiles(x86)%"),
    os.path.expandvars(r"%LOCALAPPDATA%\Programs"),
    os.path.expandvars(r"%APPDATA%\..\Local\Programs"),
)


def norm(text: str) -> str:
    """去空格标点、全角转半角、统一小写。跟 voicecmd.norm 同一套口径。"""
    t = text or ""
    out = []
    for ch in t:
        o = ord(ch)
        if 0xFF01 <= o <= 0xFF5E:
            ch = chr(o - 0xFEE0)
        out.append(ch)
    return _PUNCT.sub("", "".join(out).lower())


def _bad_name(name: str) -> bool:
    low = name.lower()
    return any(b in low for b in _BAD_WORDS)


def _ps_start_apps() -> list:
    """Get-StartApps → [{"name","appid"}]。中文靠先设 OutputEncoding 再解 UTF-8。"""
    cmd = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
           "$ProgressPreference='SilentlyContinue';"
           "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress")
    try:
        p = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd],
            capture_output=True, timeout=25, creationflags=CREATE_NO_WINDOW)
        raw = (p.stdout or b"").decode("utf-8", "replace").strip()
        if not raw:
            return []
        data = json.loads(raw)
        if isinstance(data, dict):
            data = [data]
        out = []
        for d in data:
            name = str(d.get("Name") or "").strip()
            appid = str(d.get("AppID") or "").strip()
            if name and appid:
                out.append({"name": name, "appid": appid})
        return out
    except Exception:
        return []


def _plausible_exe(stem: str) -> bool:
    """目录里翻出来的 exe：只留"像个能点的软件"的，别把 bz.exe / web32.exe 收进来。"""
    if len(stem) < 3:
        return False
    if re.fullmatch(r"[a-z0-9_.-]{1,5}", stem):        # bz / web32 / x64 这类短技术名
        return False
    if stem.lower() in _SKIP_DIRS:
        return False
    return True


def _scan_exe(limit: int = 400) -> list:
    """浅扫常见安装目录里的 .exe，给没开始菜单快捷方式的软件兜底。"""
    found = []
    seen = set()
    for root in EXE_ROOTS:
        if not root or not os.path.isdir(root):
            continue
        root = os.path.abspath(root)
        try:
            for dirpath, dirnames, filenames in os.walk(root):
                depth = dirpath[len(root):].count(os.sep)
                if depth >= 3:
                    dirnames[:] = []
                dirnames[:] = [d for d in dirnames
                               if d.lower() not in _SKIP_DIRS and not d.startswith(".")]
                for fn in filenames:
                    if not fn.lower().endswith(".exe"):
                        continue
                    low = fn.lower()
                    if any(b in low for b in _BAD_EXE):
                        continue
                    stem = os.path.splitext(fn)[0]
                    if not _plausible_exe(stem):
                        continue
                    path = os.path.join(dirpath, fn)
                    if path in seen or not os.path.isfile(path):
                        continue
                    seen.add(path)
                    found.append({"name": stem, "path": path})
                    if len(found) >= limit:
                        return found
        except OSError:
            continue
    return found


class AppIndex:
    """索引 + 查找 + 启动。线程安全靠"只读快照"，重建时整体替换。"""

    def __init__(self, cache_path: str):
        self.path = cache_path
        self.items = []
        self.built_at = 0.0
        self._loaded = False

    # ---- 缓存
    def load(self) -> bool:
        if self._loaded:
            return bool(self.items)
        self._loaded = True
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.items = data.get("apps") or []
            self.built_at = float(data.get("built_at") or 0)
        except Exception:
            self.items = []
            self.built_at = 0.0
        return bool(self.items)

    def ensure(self, max_age_days: float = 7.0) -> int:
        """没索引、或索引太旧，就重扫一次。返回条目数。"""
        if self.load() and (time.time() - self.built_at) < max_age_days * 86400:
            return len(self.items)
        return self.rebuild()

    def rebuild(self) -> int:
        items = []
        seen_keys = set()

        for d in _ps_start_apps():
            name, appid = d["name"], d["appid"]
            if appid.lower().startswith(("http://", "https://")):
                continue                       # 开始菜单里的网页快捷方式，跳过
            if _bad_name(name):
                continue
            key = norm(name)
            if not key or key in seen_keys:
                continue
            seen_keys.add(key)
            items.append({"name": name, "key": key, "kind": "appid", "appid": appid})

        for d in _scan_exe():
            name, path = d["name"], d["path"]
            if _bad_name(name):
                continue
            key = norm(name)
            if not key or key in seen_keys:
                continue
            # 目录名往往比 exe 名更接近用户嘴里的叫法（…\微信\WeChat.exe）
            seen_keys.add(key)
            items.append({"name": name, "key": key, "kind": "exe", "path": path})

        self.items = items
        self.built_at = time.time()
        self._loaded = True
        self._save()
        return len(items)

    def _save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"built_at": self.built_at, "apps": self.items},
                          f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            pass

    # ---- 查找
    def find(self, query: str):
        """按人话找应用。绝对路径直通 > 精确 > 别名 > 包含。找不到返回 None。"""
        raw = (query or "").strip().strip('"')
        # 用户在指令表里填的就是某个 exe 的路径：不必再去索引里绕一圈
        if os.path.isfile(raw) and raw.lower().endswith(_LAUNCHABLE):
            return {"name": os.path.splitext(os.path.basename(raw))[0],
                    "key": norm(os.path.splitext(os.path.basename(raw))[0]),
                    "kind": "file", "path": raw}

        if not self.load():
            self.ensure()
        q = norm(query)
        if not q:
            return None
        m = _VERB.match(q)
        if m:
            q = m.group(1)
        q = _ALIAS.get(q, q)
        q = norm(q)
        if len(q) < 2:
            return None

        for e in self.items:
            if e.get("key") == q:
                return e

        cands = []
        for e in self.items:
            k = e.get("key") or ""
            if not k:
                continue
            if q in k or k in q:
                # 长度越接近越可能是同一个；同长度时名字短的更"主干"
                cands.append((abs(len(k) - len(q)), len(k), e))
        if not cands:
            return None
        cands.sort(key=lambda x: (x[0], x[1]))
        return cands[0][2]

    # ---- 启动
    def launch(self, entry: dict) -> str:
        """返回给日志看的说明。启动失败抛异常。"""
        if entry.get("kind") in ("exe", "file"):
            path = entry.get("path") or ""
            if not os.path.isfile(path):
                raise FileNotFoundError(f"{path} 不见了，请检查指令表里的路径")
            if path.lower().endswith(".exe"):
                subprocess.Popen([path], cwd=os.path.dirname(path) or None,
                                 creationflags=CREATE_NO_WINDOW)
            else:
                os.startfile(path)          # .lnk / .bat / .cmd 交给 shell
            return path

        appid = entry.get("appid") or ""
        if re.match(r"^[A-Za-z]:[\\/]", appid) and appid.lower().endswith(".exe"):
            subprocess.Popen([appid], creationflags=CREATE_NO_WINDOW)
            return appid
        # UWP / 开始菜单项都走这个：不经过 shell=True，避免带空格路径被拆
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + appid],
                         creationflags=CREATE_NO_WINDOW)
        return appid

    def open_name(self, query: str) -> str:
        """一步到位：找 + 启动。返回给人看的说明，找不到抛 LookupError。"""
        e = self.find(query)
        if not e:
            raise LookupError(f"电脑上没找到「{query}」")
        self.launch(e)
        return e.get("name") or query


def summarize(items: list, limit: int = 14) -> str:
    names = [i.get("name", "") for i in items if not _bad_name(i.get("name", ""))]
    # 只留中文/常用名，太长的一律略
    names = [n for n in names if len(n) <= 14]
    return "、".join(names[:limit]) + ("…" if len(names) > limit else "")
