package com.yan.watchmic.phone;

import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 与电脑端 receiver_app 通信的全部网络逻辑。
 *
 * 协议与手表端完全一致，电脑端不需要任何改动：
 *
 *   发现  发 "WATCHMIC" 到 UDP 9001 → 电脑回 "WATCHMIC_HOST <ip>"
 *   音频  UDP 9000，包 = magic"WMU1"(4) + seq(4) + rate(4) + 当前帧640 + 上一帧640
 *         每帧 20ms（16kHz/16bit/单声道），捎带上一帧做前向冗余
 *   控制  UDP 9000，包 = magic"WMC1"(4) + seq(4) + op(1) + dx(2) + dy(2)
 *         点击/按键类连发 3 次，电脑端按 seq 去重
 */
public class Link {

    public static final int PORT = 9000;
    public static final int DISCOVERY_PORT = 9001;
    public static final int SAMPLE_RATE = 16000;
    public static final int FRAME_SAMPLES = 320;          // 20ms
    public static final int FRAME_BYTES = FRAME_SAMPLES * 2;
    private static final int HDR = 12;
    private static final int CTRL_LEN = 13;

    private static final byte[] MAGIC_DATA = {'W', 'M', 'U', '1'};
    private static final byte[] MAGIC_END = {'W', 'M', 'U', 'E'};
    private static final byte[] MAGIC_CTRL = {'W', 'M', 'C', '1'};

    public static final int OP_MOVE = 1, OP_LEFT = 2, OP_BACK = 3,
            OP_ENTER = 4, OP_TALK_ON = 5, OP_TALK_OFF = 6, OP_SCROLL = 7;

    public interface Cb {
        void onHost(String ip);          // 发现电脑
        void onState(String text);       // 状态文字
        void onLevel(float rms);         // 0..1，录音电平
        void onTalking(boolean on);      // 录音开始/结束
    }

    private final Cb cb;
    private volatile String host = "";
    /** 给界面显示用的排查数据 */
    public volatile int sendCount = 0;
    public volatile String lastReply = "";
    private DatagramSocket sock;
    private InetAddress addr;
    private final AtomicBoolean audioOn = new AtomicBoolean(false);
    private int seq = 0;
    private Thread audioThread;

    public Link(Cb cb) {
        this.cb = cb;
    }

    public String host() {
        return host;
    }

    public boolean connected() {
        return !host.isEmpty() && sock != null;
    }

    // ---------------------------------------------------------------- 发现

    /** 广播找电脑。扫描期间会连续发三次，电脑那边回一条就够。 */
    public void discover() {
        new Thread(() -> {
            DatagramSocket s = null;
            try {
                s = new DatagramSocket();
                s.setBroadcast(true);
                s.setSoTimeout(400);
                byte[] msg = "WATCHMIC".getBytes("US-ASCII");
                InetAddress all = InetAddress.getByName("255.255.255.255");

                for (int i = 0; i < 3; i++) {
                    try {
                        s.send(new DatagramPacket(msg, msg.length, all, DISCOVERY_PORT));
                        sendCount++;
                    } catch (Exception ignored) {
                    }
                    // 有些机型对 255.255.255.255 有限制，再补一发子网广播
                    String sub = subnetBroadcast();
                    if (sub != null) {
                        try {
                            s.send(new DatagramPacket(msg, msg.length,
                                    InetAddress.getByName(sub), DISCOVERY_PORT));
                            sendCount++;
                        } catch (Exception ignored) {
                        }
                    }
                    Thread.sleep(180);
                }

                long end = System.currentTimeMillis() + 2200;
                byte[] buf = new byte[128];
                android.util.Log.i("watchmic", "discover: 广播已发出，开始等回复");
                while (System.currentTimeMillis() < end) {
                    DatagramPacket p = new DatagramPacket(buf, buf.length);
                    try {
                        s.receive(p);
                    } catch (java.net.SocketTimeoutException te) {
                        // 只是这一轮没等到，继续等，别直接放弃
                        continue;
                    } catch (Exception e) {
                        android.util.Log.w("watchmic", "discover: receive 失败 " + e);
                        break;
                    }
                    String r = new String(p.getData(), 0, p.getLength(), "US-ASCII").trim();
                    android.util.Log.i("watchmic", "discover: 收到 " + r + " 来自 " + p.getAddress());
                    lastReply = r + " ← " + p.getAddress().getHostAddress();
                    if (r.startsWith("WATCHMIC_HOST")) {
                        String ip = r.substring("WATCHMIC_HOST".length()).trim();
                        if (!ip.isEmpty()) {
                            host = ip;
                            ensureSocket();
                            cb.onHost(ip);
                            return;
                        }
                    }
                }
                cb.onState("没找到电脑");
                android.util.Log.w("watchmic", "discover: 超时，没有任何回复");
            } catch (Exception e) {
                cb.onState("找不到电脑：" + e.getClass().getSimpleName());
            } finally {
                if (s != null) {
                    try {
                        s.close();
                    } catch (Exception ignored) {
                    }
                }
            }
        }, "discover").start();
    }

    /** 由本机 IP 推一个 /24 广播地址，兜底用。 */
    private String subnetBroadcast() {
        try {
            java.util.Enumeration<java.net.NetworkInterface> ifs =
                    java.net.NetworkInterface.getNetworkInterfaces();
            while (ifs.hasMoreElements()) {
                java.net.NetworkInterface ni = ifs.nextElement();
                if (!ni.isUp() || ni.isLoopback()) continue;
                java.util.Enumeration<InetAddress> as = ni.getInetAddresses();
                while (as.hasMoreElements()) {
                    InetAddress a = as.nextElement();
                    if (a instanceof java.net.Inet4Address && !a.isLoopbackAddress()) {
                        byte[] b = a.getAddress();
                        return (b[0] & 0xff) + "." + (b[1] & 0xff) + "."
                                + (b[2] & 0xff) + ".255";
                    }
                }
            }
        } catch (Exception ignored) {
        }
        return null;
    }

    private synchronized void ensureSocket() {
        if (addr != null) return;
        try {
            addr = InetAddress.getByName(host);
            sock = new DatagramSocket();
            sock.setSendBufferSize(64 * 1024);
        } catch (Exception e) {
            sock = null;
            addr = null;
        }
    }

    public void setHost(String ip) {
        this.host = ip == null ? "" : ip.trim();
        synchronized (this) {
            try {
                addr = this.host.isEmpty() ? null : InetAddress.getByName(this.host);
            } catch (Exception e) {
                addr = null;
            }
            if (sock == null) {
                try {
                    sock = new DatagramSocket();
                } catch (Exception ignored) {
                }
            }
        }
    }

    private void send(byte[] buf, int len) {
        DatagramSocket s = sock;
        InetAddress a = addr;
        if (s == null || a == null) {
            android.util.Log.w("watchmic", "send 跳过：sock=" + (s != null) + " addr=" + (a != null));
            return;
        }
        try {
            s.send(new DatagramPacket(buf, len, a, PORT));
        } catch (Exception e) {
            android.util.Log.e("watchmic", "send 失败: " + e);
        }
    }

    // ---------------------------------------------------------------- 控制

    /** op 见常量；点击和按键会自动连发三次，电脑端按 seq 去重。 */
    /**
     * 控制包必须离开主线程再发：onTouchEvent 跑在 UI 线程，直接 socket.send 会触发
     * NetworkOnMainThreadException，而异常被 catch 吞掉后表现为「点了没反应」。
     * 单线程队列同时保证发出的顺序不乱。
     */
    private final java.util.concurrent.ExecutorService tx =
            java.util.concurrent.Executors.newSingleThreadExecutor();

    public void ctrl(final int op, final int dx, final int dy) {
        if (!connected()) {
            android.util.Log.w("watchmic", "ctrl 丢弃：未连接");
            return;
        }
        tx.execute(() -> sendCtrlNow(op, dx, dy));
    }

    private void sendCtrlNow(int op, int dx, int dy) {
        byte[] buf = new byte[CTRL_LEN];
        System.arraycopy(MAGIC_CTRL, 0, buf, 0, 4);
        putInt(buf, 4, seq++);
        buf[8] = (byte) op;
        buf[9] = (byte) ((dx >> 8) & 0xff);
        buf[10] = (byte) (dx & 0xff);
        buf[11] = (byte) ((dy >> 8) & 0xff);
        buf[12] = (byte) (dy & 0xff);
        int times = op == OP_MOVE ? 1 : 3;
        // 临时 socket 发：成员 sock 在部分机型上会静默失效，而每次新建的连接都稳
        InetAddress a = addr;
        if (a == null) {
            android.util.Log.w("watchmic", "ctrl 无地址");
            return;
        }
        try (DatagramSocket tmp = new DatagramSocket()) {
            for (int i = 0; i < times; i++) {
                tmp.send(new DatagramPacket(buf, CTRL_LEN, a, PORT));
            }
        } catch (Exception e) {
            android.util.Log.e("watchmic", "ctrl 发送失败: " + e);
        }
    }

    // ---------------------------------------------------------------- 音频

    public void talkStart() {
        if (audioOn.get()) return;
        audioOn.set(true);
        ctrl(OP_TALK_ON, 0, 0);
        cb.onTalking(true);
        audioThread = new Thread(this::audioLoop, "audio");
        audioThread.start();
    }

    public void talkStop() {
        if (!audioOn.get()) return;
        audioOn.set(false);
        ctrl(OP_TALK_OFF, 0, 0);
    }

    public boolean talking() {
        return audioOn.get();
    }

    /** 换电脑或退出时把收音彻底停掉。 */
    public void shutdown() {
        audioOn.set(false);
        DatagramSocket s = sock;
        sock = null;
        addr = null;
        if (s != null) {
            try {
                s.close();
            } catch (Exception ignored) {
            }
        }
    }

    private void audioLoop() {
        AudioRecord rec = null;
        try {
            int min = AudioRecord.getMinBufferSize(SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            int size = Math.max(min > 0 ? min : 4096, FRAME_BYTES * 8);
            rec = new AudioRecord(MediaRecorder.AudioSource.MIC, SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, size);
            if (rec.getState() != AudioRecord.STATE_INITIALIZED) {
                cb.onState("麦克风打不开");
                audioOn.set(false);
                cb.onTalking(false);
                return;
            }
            rec.startRecording();

            byte[] pcm = new byte[FRAME_BYTES];
            byte[] prev = null;
            byte[] pkt = new byte[HDR + FRAME_BYTES * 2];
            System.arraycopy(MAGIC_DATA, 0, pkt, 0, 4);
            int s = 0;

            while (audioOn.get()) {
                int got = 0;
                while (got < FRAME_BYTES && audioOn.get()) {
                    int n = rec.read(pcm, got, FRAME_BYTES - got);
                    if (n <= 0) break;
                    got += n;
                }
                if (got <= 0) continue;

                int off = 0;
                if (prev != null) {
                    System.arraycopy(prev, 0, pkt, HDR, FRAME_BYTES);
                    off = FRAME_BYTES;
                }
                System.arraycopy(pcm, 0, pkt, HDR + off, got);
                putInt(pkt, 4, s++);
                putInt(pkt, 8, SAMPLE_RATE);
                send(pkt, HDR + off + got);
                cb.onLevel(rms(pcm, got));

                if (prev == null) prev = new byte[FRAME_BYTES];
                System.arraycopy(pcm, 0, prev, 0, got);
                if (got < FRAME_BYTES) {
                    java.util.Arrays.fill(prev, got, FRAME_BYTES, (byte) 0);
                }
            }

            // 结束包连发三次：电脑端靠它把最后半句冲刷出来
            byte[] end = new byte[HDR];
            System.arraycopy(MAGIC_END, 0, end, 0, 4);
            putInt(end, 4, s);
            putInt(end, 8, SAMPLE_RATE);
            for (int i = 0; i < 3; i++) {
                send(end, HDR);
            }
        } catch (Exception e) {
            cb.onState("推流中断：" + e.getClass().getSimpleName());
        } finally {
            if (rec != null) {
                try {
                    rec.stop();
                } catch (Exception ignored) {
                }
                try {
                    rec.release();
                } catch (Exception ignored) {
                }
            }
            audioOn.set(false);
            cb.onTalking(false);
        }
    }

    private static float rms(byte[] pcm, int len) {
        long sum = 0;
        int n = len / 2;
        if (n <= 0) return 0f;
        for (int i = 0; i < n; i++) {
            int lo = pcm[i * 2] & 0xff;
            int hi = pcm[i * 2 + 1];
            short v = (short) ((hi << 8) | lo);
            sum += (long) v * v;
        }
        double r = Math.sqrt(sum / (double) n) / 32768.0;
        return (float) Math.min(1.0, r * 3.2);
    }

    private static void putInt(byte[] b, int off, int v) {
        b[off] = (byte) ((v >> 24) & 0xff);
        b[off + 1] = (byte) ((v >> 16) & 0xff);
        b[off + 2] = (byte) ((v >> 8) & 0xff);
        b[off + 3] = (byte) (v & 0xff);
    }
}
