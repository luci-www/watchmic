# 腕麦 · WatchMic

**中文** · **[English](README.md)**

把手表变成电脑的**无线麦克风和触控板**。

按住手表上的麦克风键说话，文字就落进当前光标所在的输入框——微信、浏览器、编辑器都行；
在表盘上滑动移光标，轻点左键，转表冠滚屏。全程走局域网，不经过任何服务器，录音不出本机。

![腕麦工作时的样子](docs/images/demo.gif)

*界面示意：由真实界面逐帧渲染合成，不是录屏。按住手表麦克风时电平环跟着跳，松手后文字落进当前输入框。*

> 已在 OPPO Watch 3 Pro（Wear OS 2 / Android 11）与 Windows 11 上实测通过。
> 其他带 Wi-Fi、麦克风和经典蓝牙的 Android 手表理论上都可以，但未验证。

---

## 为什么不用蓝牙传音频

Windows 做不到。蓝牙音频协议里，电脑只能扮演 **AG（音频网关）**——它去连接耳机，而不能扮演
**HF（免提端）**去接收手机或手表的麦克风。想把声音从手表推到电脑，系统层面就没有这条路，
除非两端都换固件。

所以腕麦改走局域网：16kHz 单声道 PCM，20ms 一包走 UDP。延迟约 130ms，不用配对，什么路由器都能用。

## 工作原理

```
音频  手表 MIC ──(16kHz/16bit，20ms 一包，带前向冗余)──► UDP :9000 ──► 抖动缓冲 ──► VB-CABLE
控制  滑动/表冠 ──(WMC1，13 字节)─────────────────────► UDP :9000 ──► pynput ──► 真实鼠标键盘
发现  手表广播 9001 ──► 电脑应答自己的局域网 IP
蓝牙  手表 ──(RFCOMM 通道 12)──► 电脑 ──► 递送「Wi-Fi 名 + 密码 + 电脑 IP」
USB   手表 ──(TCP)──► adb reverse ──► 电脑 :9000    （只有麦克风，没有触控）
```

音频和控制共用一个端口，靠 4 字节 magic 区分（音频 `WMU1`，控制 `WMC1`）。每个音频包都捎带
上一帧做前向冗余，丢一包不会听出断点。

## 功能

| | |
|---|---|
| 无线麦克风 | 16kHz / 16bit 单声道，20ms 一包，端到端约 130ms |
| 触控板 | 按速度加速的光标移动、轻点左键、退格、回车 |
| 表冠滚屏 | 转表冠滚动当前窗口，速度可调 |
| 离线语音指令 | 说「小麦 打开记事本」，本地 Vosk 识别，不联网不上传 |
| 连接自检 | 连不上时直接说清原因，不让人猜 |
| 开机自启 | 可选驻留托盘，登录后自动开始接收 |
| 不依赖云 | 数据只在局域网内流动 |

## 环境要求

**电脑** — Windows 10/11。只有从源码运行才需要 Python 3.10+。
想让声音进输入法或别的软件当麦克风，需要装虚拟声卡
[VB-CABLE](https://vb-audio.com/Cable/)；不装也能用，只是录音只落盘。

**手表** — Android 6.0+，有 Wi-Fi 和麦克风。手表和电脑必须在同一个局域网内。

**语音指令（可选）** — 本地识别要一个 Vosk 模型，体积太大不适合放进仓库。下载
[vosk-model-small-cn-0.22](https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip)
后解压到 `models/`，让路径变成 `models/vosk-model-small-cn-0.22/`，或者直接跑脚本：

```bash
python fetch_model.py
```

没有模型时听写照常可用，只是「小麦 打开记事本」这类指令用不了，日志里会出现
`Failed to create a model`。

> **唤醒词是「小麦」。** 最初用的是「腕麦」，但识别器几乎每次都把它听成「外卖」，
> 所以换成了这两个常见字。同音的「晓麦」「筱麦」直接就能唤醒；
> 而「小卖」（小卖部）、「小迈」这类日常词只当弱唤醒——后面必须紧跟一条能认出来的指令才动作，
> 平时说话不会误触发。

## 快速开始

1. **电脑** — 双击 `腕麦.exe`；或从源码运行：

   ```bash
   pip install PySide6 numpy sounddevice psutil
   python receiver_app.py
   ```

2. **手表** — 安装 `watchmic.apk`：

   ```bash
   adb install -r watchmic.apk
   adb shell pm grant com.yan.watchmic android.permission.RECORD_AUDIO
   ```

   ![手表端界面](docs/images/watch.gif)

   发现成功时，手表顶部会显示电脑的 IP。按住中间按钮说话——圆点变红、显示「录音」。
   滑动移光标，双击左键，转表冠滚屏。

3. **连同一个网** — 把手表连到电脑所在的那台路由器。按住手表麦克风，电脑会自动找到它。

4. **把声音接出去** — 在「输出设备」里选虚拟声卡，然后按一次 **停止 → 开始** 重建音频流；
   再把输入法的麦克风指向 `CABLE Output`。

## 手机版

手表不是唯一能驱动电脑的设备。手机端走**同一套协议**，电脑那边完全不用改——它分辨不出来的是哪块设备。

![手机版界面](docs/images/phone-main.png)

手机屏幕比手表大得多，所以布局是刻意做得不一样的：

| | 手表 | 手机 |
|---|---|---|
| 触控板 | 小圆形区域 | **整块屏幕** |
| 按键 | 一排方形按钮 | 「删除」/「按住说话」/「回车」，直接用中文 |
| 滚轮 | 物理表冠 | **右边缘上下滑动** |
| 说话 | 只能按住 | 按住，或点一下开始/再点一下结束 |

```bash
adb install -r watchmic-phone.apk
adb shell pm grant com.yan.watchmic.phone android.permission.RECORD_AUDIO
```

包名是 `com.yan.watchmic.phone`，和手表端共存，不会互相覆盖。

右上角齿轮进设置：说话方式切换，加上震动反馈、防误触（录音时锁住删除和回车，避免松手那一下误触把刚打的字删掉）、右边缘滚轮三个开关。

## 首次使用

第一次打开腕麦会弹出**连接自检**，它读一遍当前网络，把状态说清楚，并给出下一步能点的按钮。
三种典型情况：

**电脑有 Wi-Fi，手表还没连上来**

![自检：有线，手表未连接](docs/images/setup-wired.png)

**两边都连上了**

![自检：已连接](docs/images/setup-ok.png)

**电脑插网线，又不知道 Wi-Fi 密码** —— 可以让腕麦通过蓝牙把电脑存过的 Wi-Fi 推给手表，
也可以手动填一份：

![手动填写 Wi-Fi](docs/images/manual-wifi.png)

手动填的这份存在本地 `receiver_app.json` 里，等手表通过蓝牙连上来时转给它，不会上传到任何地方。

## 网络组合

| 电脑 | 手表 | 结果 |
|---|---|---|
| Wi-Fi | 同一个 Wi-Fi | 最好的情况，自动发现。 |
| 网线 | 同一台路由器的 Wi-Fi | 可用。路由器把有线和无线桥在同一子网。 |
| 网线 | **另一台**路由器的 Wi-Fi | 不可用。不同子网，中间没有路由。 |
| 网线，电脑不连 Wi-Fi | 手表还没联网 | 用**蓝牙递送**：电脑把存过的 Wi-Fi（最多 12 个，含密码）一次性发给手表，手表加成「网络建议」后自己挑一个连上。 |
| 任意 | USB 数据线 | `adb reverse tcp:9000 tcp:9000`，然后连 `127.0.0.1`。只有麦克风。 |

> **蓝牙递送需要先配对一次。** 在 Windows「设置 → 蓝牙」里把手表和电脑配上，之后每次打开
> 腕麦，手表会自动向电脑索取 Wi-Fi 配置。注意有些手表（包括 OPPO Watch 3 Pro）的蓝牙设置里
> 根本没有「配对新设备」入口，这种情况下配对只能从电脑端发起。

## 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 显示已连接，但打不出字 | 声音到了电脑，但没送进虚拟声卡 | 在「输出设备」里选虚拟声卡，再按 **停止 → 开始** |
| 日志里有「只落盘，不播到声卡」 | 配置里 `device` 是空的 | 同上 |
| 手表一直不出现 | 两边不在同一网段，或路由器开了 AP 隔离 | 接同一台路由器；关掉「AP 隔离」和访客网络 |
| 光标能动，但没有声音 | 手表上的录音权限没给 | `adb shell pm grant com.yan.watchmic android.permission.RECORD_AUDIO` |
| 用一会儿就断 | 手表进入 Wi-Fi 深度省电 | 推流期间腕麦会持有高性能 Wi-Fi 锁；检查手表省电策略 |
| 输入法听到的是房间里的声音 | 输入法用的是电脑自带麦克风 | 把输入法的麦克风改成 `CABLE Output` |

日志就在程序旁边：`receiver_app.log`。自检窗口随时可以从托盘菜单重新打开。

## 从源码构建

**电脑端**

```bash
python build_exe.py     # 产出 腕麦.exe + _runtime/
```

**手表端**

```bash
cd android
bash build.sh           # aapt2 + javac + d8 + apksigner，不需要 Gradle
```

`android/build.sh` 需要本机有 Android SDK 和 JDK 17，脚本开头的路径按自己的环境改。

**关于签名。** 仓库里**不放私钥**——公开的密钥等于让任何人都能签出被 Android 认定为
「我的正式更新」的包。`build.sh` 会读 `android/release.keystore`，也可以用
`SIGN_KEYSTORE` / `SIGN_ALIAS` / `SIGN_PASS` 指定别的位置。文件不存在时会退回到一个一次性
调试密钥，保证本地能构建，但那个密钥**不能用于分发**。自己生成一个：

```bash
keytool -genkeypair -keystore android/release.keystore -alias watchmic \
  -keyalg RSA -keysize 2048 -validity 10950
```

换签名后，已装的旧版本要先卸载，否则 Android 会以
`INSTALL_FAILED_UPDATE_INCOMPATIBLE` 拒绝安装。

## 协议说明

| 包 | 长度 | 结构 |
|---|---|---|
| `WMU1` 音频 | 12 + 2×640 B | `magic(4) seq(4) rate(4)`，随后是当前帧 + 上一帧 |
| `WMUE` 结束 | 12 B | 同样的头，表示这一段说完了 |
| `WMC1` 控制 | 13 B | `magic(4) seq(4) op(1) dx(2) dy(2)` |
| 发现 | 文本 | 手表发 `WATCHMIC`，电脑回 `WATCHMIC_HOST <ip>` |
| 蓝牙配置 | 一行 JSON | `{app, v, ssid, psk, sec, host, port, networks[]}` |

控制 op：`1` 移动、`2` 左键、`3` 退格、`4` 回车、`5` 按住 Ctrl+Win、`6` 释放、`7` 滚轮。
点击和按键连发三次，电脑端按 `seq` 去重——因为丢一次点击和「没反应」在体感上分不出来。

## 已知限制

- **触控必须走 Wi-Fi 或 USB。** 蓝牙只传麦克风，RFCOMM 那条链路不带控制包。
- **只支持 Windows。** 电脑端依赖 WASAPI、`netsh` 和 Win32 的 RFCOMM socket。
- **同时只能连一块表。** 接收端只绑一个端口。
- **语音指令需要 Vosk 模型**，放在 `models/`。没有模型时听写照常，只是「小麦 打开 XX」用不了。

## 许可

MIT。第三方组件各自遵循其许可：Vosk（Apache-2.0）、PySide6（LGPL-3.0）、
VB-CABLE（VB-Audio 的捐赠版软件）。
