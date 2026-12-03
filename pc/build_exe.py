# -*- coding: utf-8 -*-
"""build_exe.py — 把电脑接收端打包成「一个小 exe + 一个运行时文件夹」。

    python build_exe.py

产物（都在本目录）：

    腕麦.exe          启动器，只有几 MB，双击即用
    _runtime/         运行时：Python、Qt、numpy、vosk 运行库都在这儿
    models/           识别模型（66 MB），本来就不进包，程序自己会找

为什么不再打成单文件
--------------------
单文件 exe 的 76 MB 里，绝大部分是 Qt 和 numpy 的 DLL，被压进同一个 exe，
副作用是每次启动都要把整包解压到临时目录（冷启动 2~4 秒），杀毒软件也更容易
把它当成可疑文件。拆成「启动器 + 运行时」之后：

    * exe 本身只有 2~4 MB，和普通桌面软件一个量级；
    * 启动不用解压，冷启动 0.5 秒左右；
    * 哪个体积大一眼能看见（都在 _runtime 里），想腾地方直接删 _runtime 里的
      用不上的东西也行（不建议，删错要重新打包）。

代价：`腕麦.exe` 必须和 `_runtime` 待在同一个目录里。挪位置要连同文件夹一起挪，
桌面快捷方式指向这个 exe，所以快捷方式不用重建。
"""

import os
import shutil
import subprocess
import sys

APP = os.path.dirname(os.path.abspath(__file__))
NAME = "WatchMic"                      # PyInstaller 内部名用 ASCII，产物再改成中文名
RUNTIME = "_runtime"                   # 运行时文件夹名（PyInstaller 的 contents-directory）
TARGET_EXE = os.path.join(APP, "腕麦.exe")
TARGET_RT = os.path.join(APP, RUNTIME)

# 装了这个项目也用不上、但 PyInstaller 会顺着可选导入拖进来的东西。
# 这台机器 user-site 里有一堆数据科学包，不排掉就是 200 MB 起步。
EXCLUDES = [
    "torch", "torchvision", "torchaudio", "transformers", "datasets",
    "pandas", "scipy", "numba", "llvmlite", "pyarrow", "fsspec",
    "matplotlib", "IPython", "jupyter", "notebook", "PIL", "tkinter",
    "pytest", "docutils", "sphinx", "setuptools", "pip",
    # 只排「转写器」那一支才用到的东西。
    # 注意：vosk 的 __init__ 里 import 了 srt / requests / tqdm / cffi，
    # 而 sounddevice 也依赖 cffi，这几个千万别排 —— 排掉就是
    # 「语音指令不可用」+「找不到输出设备」两个功能一起瘸。
    "websockets", "werkzeug", "flask", "jinja2", "yaml",
    "cryptography", "OpenSSL", "paramiko", "torchtext", "onnx",
]

# 只用到 QtCore/QtGui/QtWidgets，其余 Qt 模块一个都不需要
QT_EXCLUDES = [
    "QtWebEngineCore", "QtWebEngineWidgets", "QtWebEngineQuick",
    "QtQml", "QtQuick", "QtQuick3D", "QtQuickWidgets", "QtQuickControls2",
    "QtNetwork", "QtSql", "QtTest", "QtDBus", "QtXml", "QtPrintSupport",
    "QtMultimedia", "QtMultimediaWidgets", "QtCharts", "QtDataVisualization",
    "Qt3DCore", "Qt3DRender", "Qt3DInput", "Qt3DAnimation", "Qt3DExtras",
    "QtSensors", "QtSerialPort", "QtWebSockets", "QtWebChannel",
    "QtBluetooth", "QtNfc", "QtPositioning", "QtLocation",
    "QtDesigner", "QtHelp", "QtUiTools", "QtPdf", "QtPdfWidgets",
    "QtOpenGL", "QtOpenGLWidgets", "QtSvg", "QtSvgWidgets", "QtConcurrent",
]

ARGS = [
    sys.executable, "-m", "PyInstaller",
    "--noconfirm", "--clean", "--windowed",
    "--name", NAME,
    # 运行时全部进 _runtime，不让几百个 DLL 散在 exe 旁边
    "--contents-directory", RUNTIME,
    "--icon", os.path.join(APP, "assets", "watchmic.ico"),
    "--add-data", "assets" + os.pathsep + "assets",
    # vosk 没有官方 hook：只收它的 DLL（libvosk + mingw 运行库），
    # 不收 transcriber 那些用不上的子模块（那会把 requests/websockets 拖进来）
    "--collect-binaries", "vosk",
    "--hidden-import", "vosk",
    # pynput 的后端是运行时按平台动态导入的，静态分析扫不到
    "--hidden-import", "pynput.keyboard._win32",
    "--hidden-import", "pynput.mouse._win32",
]

# ---------------------------------------------------------------- 打包后修剪
#
# PyInstaller 的 PySide6 hook 是按「把 PySide6 目录里的 Qt DLL 全收进来」办事的，
# 光在 --exclude-module 里写 QtQuick 没用，DLL 照样进 _runtime（实测白占 40 MB）。
# 所以打完包再按下面的名单删一遍。删的都是这个程序绝对不会加载的东西：
#     Qt6Quick / Qt6Qml*  —— 我们没有 QML 界面
#     Qt6Pdf              —— 不生成 / 不显示 PDF
#     Qt6Svg / Qt6Network —— 图标是程序里画的，也不联网请求
#     opengl32sw.dll      —— 软件 OpenGL 兜底，纯 QPainter 光栅绘制用不到
# 删完必须启动一次验证（见 build 结尾的提示）。加新功能用到 Qt 其它模块时，
# 记得把对应的名字从这里去掉。
TRIM_FILES = [
    "opengl32sw.dll",
    "Qt6Quick.dll", "Qt6Qml.dll", "Qt6QmlModels.dll", "Qt6QmlMeta.dll",
    "Qt6QmlWorkerScript.dll", "Qt6QmlCompiler.dll",
    "Qt6Pdf.dll", "Qt6Svg.dll", "Qt6Network.dll", "Qt6VirtualKeyboard.dll",
    "Qt6Charts.dll", "Qt6Multimedia.dll",
    "QtQuick.pyd", "QtQml.pyd", "QtPdf.pyd", "QtPdfWidgets.pyd",
    "QtSvg.pyd", "QtSvgWidgets.pyd", "QtNetwork.pyd", "QtSql.pyd",
    "QtTest.pyd", "QtMultimedia.pyd", "QtVirtualKeyboard.pyd",
    "QtDesigner.pyd", "QtHelp.pyd", "QtUiTools.pyd", "QtWebEngineCore.pyd",
    "QtWebEngineWidgets.pyd", "QtWebEngineQuick.pyd", "QtWebChannel.pyd",
    "QtWebSockets.pyd", "QtBluetooth.pyd", "QtNfc.pyd", "QtPositioning.pyd",
    "QtSensors.pyd", "QtSerialPort.pyd", "QtDBus.pyd", "QtXml.pyd",
    "QtOpenGL.pyd", "QtOpenGLWidgets.pyd", "QtConcurrent.pyd",
]
TRIM_DIRS = ["plugins/platforminputcontexts", "plugins/sqldrivers",
             "plugins/tls", "plugins/networkinformation", "plugins/qmltooling"]
# Qt 自带的多语言翻译只留中文，其余十几个语种合起来 7 MB
KEEP_TRANSLATIONS = ("qt_zh_CN.qm", "qtbase_zh_CN.qm")

# 排除项和入口脚本补进命令行（放在修剪配置之后，方便上面读）
for _m in EXCLUDES:
    ARGS += ["--exclude-module", _m]
for _m in QT_EXCLUDES:
    ARGS += ["--exclude-module", "PySide6." + _m]
ARGS.append(os.path.join(APP, "receiver_app.py"))


def _mb(path: str) -> float:
    """目录（或文件）占多少 MB。"""
    if os.path.isfile(path):
        return os.path.getsize(path) / 1048576
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total / 1048576


def _trim(root: str) -> float:
    """删掉运行时里确定用不上的文件，返回省下的 MB。"""
    before = _mb(root)
    qt = os.path.join(root, "PySide6")
    if os.path.isdir(qt):
        for name in TRIM_FILES:
            f = os.path.join(qt, name)
            if os.path.isfile(f):
                try:
                    os.remove(f)
                except OSError:
                    pass
        tr = os.path.join(qt, "translations")
        if os.path.isdir(tr):
            for f in os.listdir(tr):
                if f not in KEEP_TRANSLATIONS:
                    try:
                        os.remove(os.path.join(tr, f))
                    except OSError:
                        pass
    for sub in TRIM_DIRS:                 # 相对 _runtime 根目录
        shutil.rmtree(os.path.join(root, sub), ignore_errors=True)
    return before - _mb(root)


def main() -> int:
    subprocess.run(ARGS, cwd=APP, check=True)
    dist = os.path.join(APP, "dist", NAME)
    built_exe = os.path.join(dist, NAME + ".exe")
    built_rt = os.path.join(dist, RUNTIME)
    if not os.path.exists(built_exe):
        print("打包失败：没找到", built_exe)
        return 1

    # 旧文件先清掉，否则会留下上一次版本里已经不用的 DLL，越攒越多
    try:
        if os.path.exists(TARGET_EXE):
            os.remove(TARGET_EXE)
    except OSError as e:
        print(f"替换 exe 失败：{e}\n腕麦可能还在运行，先在托盘里退出再打包。")
        return 1
    shutil.copy2(built_exe, TARGET_EXE)

    if os.path.isdir(TARGET_RT):
        shutil.rmtree(TARGET_RT, ignore_errors=True)
    shutil.copytree(built_rt, TARGET_RT)
    saved = _trim(TARGET_RT)

    shutil.rmtree(os.path.join(APP, "dist"), ignore_errors=True)
    shutil.rmtree(os.path.join(APP, "build"), ignore_errors=True)

    # 自检：修剪掉的文件如果其实是必需的，这里当场就能发现
    st = os.path.join(APP, "selftest.txt")
    try:
        os.remove(st)
    except OSError:
        pass
    try:
        code = subprocess.run([TARGET_EXE, "--selftest"], cwd=APP,
                              timeout=120).returncode
    except Exception as e:
        code = -1
        print("自检没跑起来：", e)

    exe_mb = os.path.getsize(TARGET_EXE) / 1048576
    rt_mb = _mb(TARGET_RT)
    model_mb = _mb(os.path.join(APP, "models"))
    print("")
    print(f"  腕麦.exe        {exe_mb:6.1f} MB   ← 启动器，桌面快捷方式指它")
    print(f"  {RUNTIME}/        {rt_mb:6.1f} MB   ← 运行时（Qt / numpy / 语音库），已修剪 {saved:.0f} MB")
    print(f"  models/         {model_mb:6.1f} MB   ← 语音识别模型（可单独删，删了就没有语音指令）")
    print(f"  合计            {exe_mb + rt_mb + model_mb:6.1f} MB")
    print("")
    if os.path.exists(st):
        print(open(st, encoding="utf-8").read().rstrip())
    else:
        print("自检没有输出，可能是 exe 被系统策略拦了（Smart App Control）。")
    if code != 0:
        print("↑ 自检不通过：运行时里缺了上面的依赖，先别删，去 build_exe.py 的 TRIM/EXCLUDES 里找。")
    print("")
    print("提示 1：exe 和 _runtime 必须待在同一个目录，挪动要整个文件夹一起挪。")
    print("提示 2：开机自启动写的是当前 exe 的绝对路径，换位置后要在界面里重新打开一次开关。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
