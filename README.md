# WatchMic · 腕麦

**English** · **[中文文档](README.zh-CN.md)**

Turn an Android smartwatch into a **wireless microphone and trackpad** for your PC.

Hold the watch's mic button, speak, and the text lands in whatever input box has focus — WeChat,
a browser, an editor. Swipe the watch face to move the cursor, tap to click, roll the crown to
scroll. No cloud, no account, no audio ever leaves your local network.

![WatchMic in action](docs/images/demo.gif)

*Interface preview rendered frame-by-frame from the real UI, not a screen recording. Hold the
watch's mic button and the level ring responds; release and the text lands in whichever input box
has focus.*

> Tested on OPPO Watch 3 Pro (Wear OS 2 / Android 11) and Windows 11. Other Android watches with
> Wi-Fi, a microphone and Bluetooth Classic should work, but are unverified.

---

## Why

Bluetooth cannot do this on Windows. Windows' Bluetooth stack only implements the *audio gateway*
role (it talks to headsets), never the *hands-free* role, so a PC cannot act as a Bluetooth
headset that receives a phone's or watch's microphone. Sending live audio the other way, watch to
PC, over Bluetooth is therefore not possible without custom firmware on both ends.

So WatchMic sends audio over the LAN instead: 16 kHz mono PCM in 20 ms UDP frames. That gives
low latency (~130 ms end to end), no pairing ceremony, and it works with any router.

## How it works

```
Audio    watch mic ──(16kHz/16bit, 20ms frames, with FEC)──► UDP :9000 ──► jitter buffer ──► VB-CABLE
Control  swipe / crown ──(WMC1, 13 bytes)─────────────────► UDP :9000 ──► pynput ──► real mouse & keys
Discovery watch broadcasts on 9001 ──► PC replies with its own LAN IP
Bluetooth watch ──(RFCOMM ch.12)──► PC ──► hands over "Wi-Fi name + password + PC IP"
USB       watch ──(TCP)──► adb reverse ──► PC :9000    (microphone only, no control)
```

Both audio and control share port 9000 and are distinguished by a 4-byte magic (`WMU1` for audio,
`WMC1` for control). Every audio packet carries the previous frame as forward error correction, so
a single lost packet does not produce an audible gap.

## Features

| | |
|---|---|
| Wireless microphone | 16 kHz / 16-bit mono, 20 ms packets, ~130 ms end-to-end latency |
| Trackpad | cursor movement with speed-based acceleration, tap to click, backspace, enter |
| Crown scrolling | rolling the crown scrolls the focused window, adjustable gain |
| Offline voice commands | say the wake word 「小麦」 then a command — e.g. 「小麦 打开记事本」 (open notepad). Recognised by Vosk on-device, nothing uploaded |
| Connection self-check | explains *why* it is not connecting instead of leaving you guessing |
| Auto start | optional tray-resident mode, starts receiving at login |
| No cloud | everything stays on your LAN |

## Requirements

**PC** — Windows 10/11. Python 3.10+ only if you run from source. A virtual audio cable
([VB-CABLE](https://vb-audio.com/Cable/)) is needed if you want the audio to reach an input method
or any app as a microphone; without it, WatchMic still saves recordings to disk.

**Watch** — Android 6.0+ with Wi-Fi and a microphone. Both the watch and the PC must be on the
same LAN.

**Voice commands (optional)** — the offline recogniser needs a Vosk model, which is too large to
keep in this repo. Download
[vosk-model-small-cn-0.22](https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip) and
unzip it so the path becomes `models/vosk-model-small-cn-0.22/`, or let the script do it:

```bash
python fetch_model.py
```

Without the model, dictation still works end to end — only the 「小麦 …」 command phrases are
unavailable, and the log will say `Failed to create a model`.

> The wake word is 「小麦」 (xiǎomài, "wheat"). It replaced the original 「腕麦」 because the
> recogniser kept hearing the latter as 「外卖」 (takeaway). Near-homophones like 「晓麦」「筱麦」 are
> accepted directly; common words that sound similar (「小卖」 as in 小卖部, 「小迈」) only fire when
> followed by a recognisable command, so ordinary speech will not trigger them.

## Quick start

1. **PC** — run `腕麦.exe`, or from source:

   ```bash
   pip install PySide6 numpy sounddevice psutil
   python receiver_app.py
   ```

2. **Watch** — sideload `watchmic.apk`:

   ```bash
   adb install -r watchmic.apk
   adb shell pm grant com.yan.watchmic android.permission.RECORD_AUDIO
   ```

   ![Watch UI](docs/images/watch.gif)

   The watch shows the PC's IP when discovery succeeds. Hold the centre button to talk — the dot
   turns red and the label reads 录音 (recording). Swipe to move the cursor, double-tap to click,
   roll the crown to scroll.

3. **Same network** — connect the watch to the same router the PC is on. Hold the mic button on
   the watch; the PC finds it automatically.

4. **Route the audio** — pick a virtual cable in the *Output device* dropdown, then press
   **Stop → Start** so the audio stream is rebuilt. Point your input method's microphone at
   `CABLE Output`.

## Android phone

The watch is not the only device that can drive the PC. There is a phone client that speaks the
same protocol, so **nothing changes on the PC side** — it cannot tell which device is talking.

![Phone UI](docs/images/phone-main.png)

The phone has far more screen than a watch, so the layout differs deliberately:

| | Watch | Phone |
|---|---|---|
| Trackpad | small circular zone | **the entire screen** |
| Keys | one row of square buttons | 「删除」/「按住说话」/「回车」, labelled in Chinese |
| Crown scroll | physical crown | **swipe along the right edge** |
| Talk mode | press-and-hold only | press-and-hold **or** tap-to-toggle |

```bash
adb install -r watchmic-phone.apk
adb shell pm grant com.yan.watchmic.phone android.permission.RECORD_AUDIO
```

Package name is `com.yan.watchmic.phone` — it coexists with the watch app, neither overwrites the
other.

Settings (gear icon, top right) hold the talk mode toggle and three switches: vibration, key lock
(disables 删除/回车 while recording, so releasing your thumb cannot eat a keystroke), and edge scroll.

## First-time setup

On first launch WatchMic opens a **connection self-check**. It reads your network, tells you
plainly what state you are in, and offers the next step. The three situations it handles:

**PC on Wi-Fi, watch not connected yet**

![Self-check: wired, watch not connected](docs/images/setup-wired.png)

**Both sides connected**

![Self-check: connected](docs/images/setup-ok.png)

**PC on Ethernet and you do not know the Wi-Fi password** — either let WatchMic push the saved
Wi-Fi credentials to the watch over Bluetooth, or type them in manually:

![Manual Wi-Fi entry](docs/images/manual-wifi.png)

The manual entry is stored locally in `receiver_app.json` and handed to the watch over Bluetooth
when it connects. It is never uploaded anywhere.

## Network scenarios

| PC | Watch | What happens |
|---|---|---|
| Wi-Fi | same Wi-Fi | Best case. Discovery is automatic. |
| Ethernet | Wi-Fi on the same router | Works. Both are bridged into one subnet by the router. |
| Ethernet | Wi-Fi on a *different* router | Will not work. Different subnets; no route between them. |
| Ethernet, no Wi-Fi on the PC | watch not on Wi-Fi yet | Use **Bluetooth hand-over**: the PC sends its saved Wi-Fi list (up to 12, with passwords) to the watch, which adds them as network suggestions and joins one automatically. |
| Anything | USB cable | `adb reverse tcp:9000 tcp:9000`, then connect to `127.0.0.1`. Microphone only. |

> **Bluetooth hand-over needs one pairing, done once.** Pair the watch with the PC in Windows
> *Settings → Bluetooth*. After that the watch asks the PC for its Wi-Fi credentials on every
> launch. Note that some watches (including OPPO Watch 3 Pro) hide the "pair new device" entry in
> their Bluetooth settings, so the pairing has to be initiated from the PC side.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Watch says connected, no text appears | Audio reaches the PC but is not routed to the virtual cable | Pick the cable in *Output device*, then press **Stop → Start** |
| Log says `saving only, not playing to sound card` | `device` is empty in the config | Same as above |
| Watch never appears | Watch and PC on different subnets, or AP isolation enabled | Put both on the same router; disable "AP isolation" / guest network |
| Cursor moves but no audio | Mic permission denied on the watch | `adb shell pm grant com.yan.watchmic android.permission.RECORD_AUDIO` |
| Works, then stops after a while | Watch entered deep Wi-Fi sleep | WatchMic holds a high-performance Wi-Fi lock while streaming; check battery saver |
| Input method hears the room, not the watch | Input method is using the built-in mic | Set the input method's microphone to `CABLE Output` |

The log lives next to the executable as `receiver_app.log`. The self-check window can be reopened
any time from the tray menu.

## Build from source

**PC**

```bash
python build_exe.py     # produces 腕麦.exe + _runtime/
```

**Watch**

```bash
cd android
bash build.sh           # aapt2 + javac + d8 + apksigner, no Gradle required
```

`android/build.sh` expects an Android SDK and a JDK 17; edit the paths at the top of the script to
match your machine.

**Signing.** No key is committed to this repository — a public keystore would let anyone sign an
APK that Android treats as a legitimate update of mine. `build.sh` reads `android/release.keystore`
if it exists, and can be redirected with `SIGN_KEYSTORE` / `SIGN_ALIAS` / `SIGN_PASS`. If the file
is missing it falls back to a throwaway debug key so local builds still work, but that key must not
be used for distribution. To make your own:

```bash
keytool -genkeypair -keystore android/release.keystore -alias watchmic \
  -keyalg RSA -keysize 2048 -validity 10950
```

Changing the signing key means existing installs have to be removed first, otherwise Android
refuses with `INSTALL_FAILED_UPDATE_INCOMPATIBLE`.

## Protocol notes

| Packet | Size | Layout |
|---|---|---|
| `WMU1` audio | 12 + 2×640 B | `magic(4) seq(4) rate(4)` then current frame + previous frame |
| `WMUE` end | 12 B | same header, signals end of utterance |
| `WMC1` control | 13 B | `magic(4) seq(4) op(1) dx(2) dy(2)` |
| Discovery | text | watch sends `WATCHMIC`, PC replies `WATCHMIC_HOST <ip>` |
| Bluetooth config | one JSON line | `{app, v, ssid, psk, sec, host, port, networks[]}` |

Control ops: `1` move, `2` left click, `3` backspace, `4` enter, `5` hold Ctrl+Win, `6` release,
`7` scroll. Clicks and keys are sent three times and de-duplicated by `seq` on the PC, because a
dropped click is indistinguishable from "nothing happened".

## Known limitations

- **Control requires Wi-Fi or USB.** Over Bluetooth only the microphone works — RFCOMM carries the
  audio stream, not the control packets.
- **Windows only.** The PC side relies on WASAPI, `netsh` and Win32 RFCOMM sockets.
- **One watch at a time.** The receiver binds a single port; a second watch will not be served.
- **Voice commands need the Vosk model** in `models/`. Without it, dictation still works, only
  "watchmic, do X" phrases are unavailable.

## License

MIT. Third-party components keep their own licenses: Vosk (Apache-2.0), PySide6 (LGPL-3.0),
VB-CABLE (donationware by VB-Audio).
