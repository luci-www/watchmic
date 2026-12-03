package com.yan.watchmic;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.DialogInterface;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.drawable.GradientDrawable;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.net.DhcpInfo;
import android.net.wifi.WifiManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.InputType;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * 腕麦 — 手表变成电脑的麦克风 + 触控板。
 *
 * 音频：MIC → 16kHz/16bit 单声道 → UDP 直连电脑 :9000（每包 20ms，捎带上一帧做前向冗余）
 * 控制：同一端口发 WMC1 包 —— 光标位移 / 左键 / 退格删除 / 回车 / 转盘滚轮 / 按住 Ctrl+Win
 * 发现：UDP 广播 9001，电脑应答自己的局域网 IP，手表因此不用输 IP
 * USB 备用：没有 Wi-Fi 时推流到 127.0.0.1，靠 adb reverse 转发（此模式不支持控制指令）
 */
public class MainActivity extends Activity {

    private static final int PORT = 9000;
    private static final int DISCOVERY_PORT = 9001;
    private static final int SAMPLE_RATE = 16000;
    private static final int FRAME_SAMPLES = 320;          // 20ms
    private static final int FRAME_BYTES = FRAME_SAMPLES * 2;
    private static final int PERM_REQ = 1001;

    private static final byte[] MAGIC_DATA = {'W', 'M', 'U', '1'};
    private static final byte[] MAGIC_END = {'W', 'M', 'U', 'E'};
    private static final int HDR = 12;                      // magic4 + seq4 + rate4

    private static final byte[] MAGIC_CTRL = {'W', 'M', 'C', '1'};
    // op 3 原为右键，手表上没有退格键，改作「退格删除」；协议长度与去重规则不变。
    private static final int OP_MOVE = 1, OP_LEFT = 2, OP_BACK = 3,
            OP_ENTER = 4, OP_TALK_ON = 5, OP_TALK_OFF = 6, OP_SCROLL = 7;
    private static final int CTRL_LEN = 13;                 // magic4 + seq4 + op1 + dx2 + dy2

    private static final String PREFS = "watchmic";
    private static final String KEY_HOST = "host";
    private static final String KEY_SENS = "sens";

    private TextView ipView, recTag;
    private View dotView;
    private PadView pad;
    private LinearLayout hintBox;
    private TextView hint1, hint2;
    private CrownBar crownBar;

    // 转盘：AXIS_SCROLL 一次可能只给 0.5，攒够一格再发，否则会被截成 0 全丢掉
    private float crownAcc = 0f;
    private boolean crownDiag = false;
    private String crownLast = "";

    private SharedPreferences prefs;
    private volatile String host = "";
    private volatile boolean running = false;
    private volatile long sentBytes = 0;
    private volatile boolean acked = false;
    private Thread stream = null;
    private WifiManager.WifiLock wifiLock;
    private final Handler ui = new Handler(Looper.getMainLooper());

    private DatagramSocket ctrlSock;
    private InetAddress ctrlAddr;
    private String ctrlHost = "";
    private int ctrlSeq = (int) (SystemClock.elapsedRealtime() & 0x7FFFFFFF);
    // 发送必须在后台线程：UI 线程做 socket 会直接抛 NetworkOnMainThreadException。
    // 单线程保证顺序；MOVE 用标志位合并，避免 60Hz 的位移把队列塞满。
    private final ExecutorService ctrlExec = Executors.newSingleThreadExecutor();
    private final AtomicBoolean moveQueued = new AtomicBoolean(false);
    private final AtomicInteger accDx = new AtomicInteger();
    private final AtomicInteger accDy = new AtomicInteger();
    private float sens = 1.8f;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        prefs = getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        host = prefs.getString(KEY_HOST, "");
        sens = prefs.getFloat(KEY_SENS, 1.8f);

        setContentView(buildUi());
        pad.setSensitivity(sens);

        String extra = getIntent() != null ? getIntent().getStringExtra("host") : null;
        if (extra != null && !extra.isEmpty()) {
            setHost(extra);
            return;
        }
        if (wifiIp() != null) {
            setHost(host);
            discover(true);
        } else {
            setHost("127.0.0.1");
            toast("没连 Wi-Fi，走 USB 数据线");
        }
        // 蓝牙边路：配对过就直接问电脑要 Wi-Fi 名字、密码和它的 IP。
        // 没配对时几毫秒就返回，不打扰。
        btSync(false);
    }

    /**
     * 蓝牙同步一次。loud=true 时把过程都提示出来（设置里手动点的时候用），
     * 否则只有真的拿到东西才说话。
     */
    private void btSync(final boolean loud) {
        BtLink.sync(this, new BtLink.Callback() {
            @Override
            public void onConfig(String h, int port, String ssid, String psk) {
                setHost(h);
            }

            @Override
            public void onState(String text) {
                Log.i("watchmic", "bt: " + text);
                if (loud || text.startsWith("已经同步")) {
                    toast(text);
                }
            }
        });
    }

    private String wifiIp() {
        try {
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            int ip = wm.getConnectionInfo().getIpAddress();
            if (ip == 0) return null;
            return String.format("%d.%d.%d.%d",
                    ip & 0xff, (ip >> 8) & 0xff, (ip >> 16) & 0xff, (ip >> 24) & 0xff);
        } catch (Exception e) {
            return null;
        }
    }

    private float dpf(float v) {
        return v * getResources().getDisplayMetrics().density;
    }

    private int dp(float v) {
        return (int) (dpf(v) + 0.5f);
    }

    private void px(TextView t, float v) {
        t.setTextSize(TypedValue.COMPLEX_UNIT_PX, dpf(v));
    }

    // ---------------- 界面 ----------------

    private View buildUi() {
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(0xFF0B0F15);

        root.addView(buildStatusBar(), barLp());
        root.addView(buildPad(), padLp());
        root.addView(buildHint(), hintLp());
        root.addView(buildCrown(), crownLp());
        root.addView(buildKeys(), keysLp());
        return root;
    }

    private FrameLayout.LayoutParams barLp() {
        FrameLayout.LayoutParams p = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        p.topMargin = dp(7);
        p.leftMargin = dp(10);
        p.rightMargin = dp(8);
        return p;
    }

    private FrameLayout.LayoutParams padLp() {
        FrameLayout.LayoutParams p = new FrameLayout.LayoutParams(dp(148), dp(148),
                Gravity.TOP | Gravity.CENTER_HORIZONTAL);
        p.topMargin = dp(25);
        return p;
    }

    private FrameLayout.LayoutParams hintLp() {
        FrameLayout.LayoutParams p = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.TOP | Gravity.CENTER_HORIZONTAL);
        p.topMargin = dp(133);
        return p;
    }

    private FrameLayout.LayoutParams keysLp() {
        FrameLayout.LayoutParams p = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(46), Gravity.BOTTOM);
        p.bottomMargin = dp(15);
        p.leftMargin = dp(8);
        p.rightMargin = dp(8);
        return p;
    }

    /** 圆盘 148dp 居中，左右各剩 20dp——这条光带就塞在右边那 20dp 里。 */
    private FrameLayout.LayoutParams crownLp() {
        FrameLayout.LayoutParams p = new FrameLayout.LayoutParams(dp(10), dp(112),
                Gravity.RIGHT | Gravity.CENTER_VERTICAL);
        p.rightMargin = dp(3);
        return p;
    }

    private View buildCrown() {
        crownBar = new CrownBar(this);
        return crownBar;
    }

    private View buildStatusBar() {
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);

        dotView = new View(this);
        GradientDrawable dg = round(0xFF4FE39C, dp(3), 0, 0);
        dotView.setBackground(dg);
        bar.addView(dotView, new LinearLayout.LayoutParams(dp(6), dp(6)));

        ipView = new TextView(this);
        ipView.setText("未连接");
        ipView.setTextColor(0xFF8FA0B5);
        px(ipView, 9.5f);
        ipView.setSingleLine(true);
        LinearLayout.LayoutParams ilp = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        ilp.leftMargin = dp(4.5f);
        bar.addView(ipView, ilp);

        recTag = new TextView(this);
        recTag.setText("录音");
        recTag.setTextColor(0xFFFFB3AA);
        px(recTag, 7.5f);
        recTag.setPadding(dp(4), dp(1.5f), dp(4), dp(1.5f));
        recTag.setBackground(round(0x2EED5F52, dp(4.5f), dp(0.5f), 0x6BED5F52));
        recTag.setVisibility(View.GONE);
        LinearLayout.LayoutParams rlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        rlp.rightMargin = dp(5);
        bar.addView(recTag, rlp);

        TextView gear = new TextView(this);
        gear.setText("设置");
        gear.setTextColor(0xFFC3CEDD);
        px(gear, 9f);
        gear.setPadding(dp(7), dp(3), dp(7), dp(3));
        gear.setBackground(round(0xFF1A222D, dp(8), dp(0.5f), 0xFF2A3543));
        gear.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                showSettings();
            }
        });
        bar.addView(gear, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return bar;
    }

    private final Runnable talkOnRunnable = new Runnable() {
        @Override
        public void run() {
            if (pad != null && pad.isTalking()) sendCtrl(OP_TALK_ON, 0, 0);
        }
    };

    private View buildPad() {
        pad = new PadView(this);
        pad.setListener(new PadView.Listener() {
            @Override
            public void onMove(int dx, int dy) {
                sendCtrl(OP_MOVE, dx, dy);
            }

            @Override
            public void onLeftClick() {
                sendCtrl(OP_LEFT, 0, 0);
                vibrate(12);
            }

            @Override
            public void onTalkStart() {
                if (beginTalk()) {
                    // 音频流刚起时 CABLE 里还只是静音，等 120ms 再按 Ctrl+Win，
                    // 否则微信输入法已经开始收音、第一两个字却是空的。
                    ui.postDelayed(talkOnRunnable, 120);
                    setRecUi(true);
                    vibrate(18);
                }
            }

            @Override
            public void onTalkEnd() {
                ui.removeCallbacks(talkOnRunnable);   // 万一手松得比 120ms 还快，别让按键卡住
                sendCtrl(OP_TALK_OFF, 0, 0);
                endTalk();
                setRecUi(false);
                vibrate(10);
            }

            @Override
            public void onIdleChanged(boolean idle) {
                hintBox.animate().alpha(idle ? 1f : 0f).setDuration(140).start();
            }
        });
        return pad;
    }

    /** 两行操作提示。用 TextView 而不是 Canvas.drawText，中文渲染更稳、行距也好控。 */
    private View buildHint() {
        hintBox = new LinearLayout(this);
        hintBox.setOrientation(LinearLayout.VERTICAL);
        hintBox.setGravity(Gravity.CENTER_HORIZONTAL);
        hint1 = hintLine("按住说话 · 拖动移动");
        hint2 = hintLine("双击左键 · 转表冠滚动");
        hintBox.addView(hint1);
        hintBox.addView(hint2);
        return hintBox;
    }

    private TextView hintLine(String s) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextColor(0xFF556376);
        px(t, 7.5f);
        t.setGravity(Gravity.CENTER);
        t.setSingleLine(true);
        return t;
    }

    private View buildKeys() {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);

        row.addView(key("删除", OP_BACK), new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.MATCH_PARENT, 1f));

        LinearLayout.LayoutParams elp = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.MATCH_PARENT, 1f);
        elp.leftMargin = dp(7);
        row.addView(key("回车", OP_ENTER), elp);
        return row;
    }

    /**
     * 一个按键：点一下发一次；按住不松会连续重复（退格删一长串字时不用一下下点）。
     * 重发由 ui Handler 驱动，松手或滑走立刻取消，不会出现「按完还在删」。
     */
    private TextView key(String text, final int op) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setGravity(Gravity.CENTER);
        t.setTextColor(0xFFC9D5E4);
        px(t, 15.5f);
        t.setLetterSpacing(0.12f);
        t.setBackground(round(0xFF161E27, dp(12.5f), dp(0.5f), 0xFF2C3949));
        t.setClickable(true);

        final Runnable[] rep = new Runnable[1];
        rep[0] = new Runnable() {
            @Override
            public void run() {
                sendCtrl(op, 0, 0);
                vibrate(8);
                ui.postDelayed(rep[0], 90);
            }
        };

        t.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                sendCtrl(op, 0, 0);
                vibrate(12);
            }
        });
        t.setOnLongClickListener(new View.OnLongClickListener() {
            @Override
            public boolean onLongClick(View v) {
                ui.postDelayed(rep[0], 220);
                return true;
            }
        });
        t.setOnTouchListener(new View.OnTouchListener() {
            @Override
            public boolean onTouch(View v, MotionEvent e) {
                int a = e.getActionMasked();
                v.setAlpha(a == MotionEvent.ACTION_DOWN ? 0.55f : 1f);
                if (a == MotionEvent.ACTION_UP || a == MotionEvent.ACTION_CANCEL) {
                    ui.removeCallbacks(rep[0]);
                }
                return false;
            }
        });
        return t;
    }

    // ---------------- 转盘（表冠 → 鼠标滚轮） ----------------

    /**
     * 表冠转动可能有两种来源，两种都收：
     *   · ACTION_SCROLL —— 标准做法，AXIS_SCROLL 就是刻度值；
     *   · VOLUME_UP/DOWN —— 有些固件直接把表冠映射成音量键（手表没有外放，
     *     不占这个键，拿来当滚轮正好）。
     * 走 dispatch* 而不是 on*，是为了抢在子 View 之前拿到，不被圆盘吞掉。
     */
    @Override
    public boolean dispatchGenericMotionEvent(MotionEvent e) {
        if (e.getActionMasked() == MotionEvent.ACTION_SCROLL) {
            float v = e.getAxisValue(MotionEvent.AXIS_SCROLL);
            if (v == 0f) {
                try {
                    v = e.getAxisValue(MotionEvent.AXIS_VSCROLL);
                } catch (Throwable ignored) {
                }
            }
            if (v != 0f) {
                onCrown(v, "SCROLL");
                return true;
            }
        }
        return super.dispatchGenericMotionEvent(e);
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        int k = e.getKeyCode();
        if (k == KeyEvent.KEYCODE_VOLUME_UP || k == KeyEvent.KEYCODE_VOLUME_DOWN) {
            if (e.getAction() == KeyEvent.ACTION_DOWN) {
                onCrown(k == KeyEvent.KEYCODE_VOLUME_UP ? 1f : -1f,
                        k == KeyEvent.KEYCODE_VOLUME_UP ? "VOL+" : "VOL-");
            }
            return true;            // 吞掉，别弹系统音量条
        }
        return super.dispatchKeyEvent(e);
    }

    /** 一次转动脉冲。v 按 Android 约定：正 = 往下翻。 */
    private void onCrown(float v, String src) {
        if (crownDiag) {
            showCrownRaw(src + "  " + v);
        }
        crownAcc += v;
        int step = (int) crownAcc;
        if (step == 0) {
            return;                 // 还不够一格，攒着
        }
        crownAcc -= step;
        if (step > 8) {
            step = 8;
        } else if (step < -8) {
            step = -8;
        }
        sendCtrl(OP_SCROLL, step, 0);
        if (crownBar != null) {
            crownBar.tick(step);
        }
        if (!crownDiag) {
            flashCrown(step);
        }
    }

    private final Runnable hintRestore = new Runnable() {
        @Override
        public void run() {
            if (hint2 == null || crownDiag) {
                return;
            }
            hint2.setText("双击左键 · 转表冠滚动");
            hint2.setTextColor(0xFF556376);
        }
    };

    /** 转了一下，把提示行临时换成方向，0.7 秒后自己复原。 */
    private void flashCrown(int step) {
        if (hint2 == null) {
            return;
        }
        ui.removeCallbacks(hintRestore);
        hint2.setText(step > 0 ? "滚轮 ↓" : "滚轮 ↑");
        hint2.setTextColor(0xFF4FE39C);
        ui.postDelayed(hintRestore, 700);
    }

    private void showCrownRaw(final String s) {
        crownLast = s;
        ui.post(new Runnable() {
            @Override
            public void run() {
                if (hint2 != null) {
                    hint2.setText(s);
                }
            }
        });
    }

    /** 转不动的时候用这个查：转一下表冠，屏上会显示到底收到了什么事件。 */
    private void toggleCrownDiag() {
        crownDiag = !crownDiag;
        ui.removeCallbacks(hintRestore);
        if (crownDiag) {
            hint1.setText("转盘诊断：转一下表冠");
            hint1.setTextColor(0xFF9BF2DA);
            hint2.setText(crownLast.isEmpty() ? "还没有收到事件" : crownLast);
            hint2.setTextColor(0xFF9BF2DA);
            toast("转表冠，屏上会显示收到的事件");
        } else {
            hint1.setText("按住说话 · 拖动移动");
            hint1.setTextColor(0xFF556376);
            hint2.setText("双击左键 · 转表冠滚动");
            hint2.setTextColor(0xFF556376);
        }
    }

    private GradientDrawable round(int fill, float radius, float strokeW, int strokeC) {
        GradientDrawable g = new GradientDrawable();
        g.setShape(GradientDrawable.RECTANGLE);
        g.setCornerRadius(radius);
        g.setColor(fill);
        if (strokeW > 0) g.setStroke((int) Math.max(1, strokeW), strokeC);
        return g;
    }

    private void setRecUi(final boolean on) {
        ui.post(new Runnable() {
            @Override
            public void run() {
                recTag.setVisibility(on ? View.VISIBLE : View.GONE);
                ipView.setTextColor(on ? 0xFFFFA79E : 0xFF8FA0B5);
                GradientDrawable dg = new GradientDrawable();
                dg.setShape(GradientDrawable.OVAL);
                dg.setColor(on ? 0xFFFF6E5F : 0xFF4FE39C);
                dotView.setBackground(dg);
            }
        });
    }

    private void toast(final String s) {
        ui.post(new Runnable() {
            @Override
            public void run() {
                Toast.makeText(MainActivity.this, s, Toast.LENGTH_SHORT).show();
            }
        });
    }

    // ---------------- 控制包 ----------------

    /**
     * 发一条控制指令。MOVE 每帧都发且可丢，只发一次；
     * 点击/按键丢一次就是「没反应」，所以连发 3 次，电脑端按 seq 去重。
     */
    private void sendCtrl(int op, int a, int b) {
        if (op == OP_MOVE) {
            accDx.addAndGet(a);
            accDy.addAndGet(b);
            if (!moveQueued.compareAndSet(false, true)) return;   // 已有一次在排队，合并进去
            ctrlExec.execute(new Runnable() {
                @Override
                public void run() {
                    moveQueued.set(false);
                    sendPacket(OP_MOVE, accDx.getAndSet(0), accDy.getAndSet(0));
                }
            });
        } else {
            final int fop = op, fa = a, fb = b;
            ctrlExec.execute(new Runnable() {
                @Override
                public void run() {
                    sendPacket(fop, fa, fb);
                }
            });
        }
    }

    /** 真正的发包，只在 ctrlExec 线程里跑。 */
    private void sendPacket(int op, int a, int b) {
        final String h = host;
        if (h == null || h.isEmpty() || h.startsWith("127.")) return;   // USB 模式无控制通道
        try {
            if (ctrlSock == null) {
                ctrlSock = new DatagramSocket();
                ctrlSock.setSendBufferSize(64 * 1024);
            }
            if (!h.equals(ctrlHost)) {
                ctrlAddr = InetAddress.getByName(h);
                ctrlHost = h;
            }
            a = Math.max(-30000, Math.min(30000, a));
            b = Math.max(-30000, Math.min(30000, b));
            byte[] buf = new byte[CTRL_LEN];
            System.arraycopy(MAGIC_CTRL, 0, buf, 0, 4);
            putInt(buf, 4, ++ctrlSeq);
            buf[8] = (byte) op;
            buf[9] = (byte) (a >> 8);
            buf[10] = (byte) a;
            buf[11] = (byte) (b >> 8);
            buf[12] = (byte) b;
            DatagramPacket p = new DatagramPacket(buf, CTRL_LEN, ctrlAddr, PORT);
            int times = op == OP_MOVE ? 1 : 3;
            for (int i = 0; i < times; i++) ctrlSock.send(p);
        } catch (Exception e) {
            Log.e("wm", "sendPacket op=" + op + " 失败: " + e);
        }
    }

    // ---------------- 设置 ----------------

    private String sensLabel() {
        if (sens < 1.5f) return "低";
        if (sens < 2.2f) return "中";
        return "高";
    }

    private void showSettings() {
        final String[] items = {
                "重新寻找电脑",
                "手动输入电脑 IP",
                "从蓝牙同步电脑",
                "指针灵敏度：" + sensLabel(),
                crownDiag ? "转盘诊断：关" : "转盘诊断：开",
                "关闭"
        };
        new AlertDialog.Builder(this)
                .setTitle("设置")
                .setItems(items, new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int which) {
                        if (which == 0) {
                            toast("正在寻找电脑…");
                            discover(false);
                        } else if (which == 1) {
                            askIp();
                        } else if (which == 2) {
                            toast("问电脑要 Wi-Fi…");
                            btSync(true);
                        } else if (which == 3) {
                            cycleSens();
                        } else if (which == 4) {
                            toggleCrownDiag();
                        }
                    }
                })
                .show();
    }

    private void cycleSens() {
        float v = sens < 1.5f ? 1.8f : (sens < 2.2f ? 2.6f : 1.2f);
        sens = v;
        pad.setSensitivity(v);
        prefs.edit().putFloat(KEY_SENS, v).apply();
        toast("灵敏度：" + sensLabel());
        showSettings();
    }

    private void askIp() {
        final EditText et = new EditText(this);
        et.setInputType(InputType.TYPE_CLASS_TEXT);
        et.setText(host);
        new AlertDialog.Builder(this)
                .setTitle("电脑 IP")
                .setView(et)
                .setPositiveButton("确定", new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int w) {
                        String v = et.getText().toString().trim();
                        if (!v.isEmpty()) {
                            setHost(v);
                            toast("已指定 " + v);
                        }
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void setHost(String h) {
        host = h;
        prefs.edit().putString(KEY_HOST, h).apply();
        ctrlHost = "";
        ctrlAddr = null;
        final String shown = h;
        ui.post(new Runnable() {
            @Override
            public void run() {
                if (shown.isEmpty()) {
                    ipView.setText("未连接");
                } else if (shown.startsWith("127.")) {
                    ipView.setText("USB 直连");
                } else {
                    ipView.setText(shown);
                }
            }
        });
    }

    // ---------------- 自动发现 ----------------

    private List<InetAddress> broadcastTargets() {
        List<InetAddress> out = new ArrayList<InetAddress>();
        try {
            out.add(InetAddress.getByName("255.255.255.255"));
        } catch (Exception ignored) {
        }
        try {
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            DhcpInfo d = wm.getDhcpInfo();
            if (d != null && d.netmask != 0) {
                int bc = (d.ipAddress & d.netmask) | ~d.netmask;
                byte[] b = new byte[]{(byte) (bc & 0xff), (byte) ((bc >> 8) & 0xff),
                        (byte) ((bc >> 16) & 0xff), (byte) ((bc >> 24) & 0xff)};
                InetAddress a = InetAddress.getByAddress(b);
                if (!out.contains(a)) out.add(a);
            }
        } catch (Exception ignored) {
        }
        return out;
    }

    private void discover(final boolean silentIfFail) {
        new Thread(new Runnable() {
            @Override
            public void run() {
                DatagramSocket ds = null;
                try {
                    ds = new DatagramSocket();
                    ds.setBroadcast(true);
                    ds.setSoTimeout(400);
                    byte[] probe = "WATCHMIC?".getBytes("US-ASCII");
                    List<InetAddress> targets = broadcastTargets();
                    long deadline = SystemClock.elapsedRealtime() + 4000;
                    byte[] buf = new byte[128];
                    DatagramPacket in = new DatagramPacket(buf, buf.length);
                    while (SystemClock.elapsedRealtime() < deadline) {
                        for (InetAddress t : targets) {
                            try {
                                ds.send(new DatagramPacket(probe, probe.length, t, DISCOVERY_PORT));
                            } catch (Exception ignored) {
                            }
                        }
                        try {
                            ds.receive(in);
                            String msg = new String(in.getData(), 0, in.getLength(), "UTF-8").trim();
                            String[] parts = msg.split("\\s+");
                            if (parts.length >= 2 && parts[0].startsWith("WATCHMIC_HOST")) {
                                setHost(parts[1]);
                                toast("已连 " + parts[1]);
                                return;
                            }
                        } catch (Exception ignored) {
                        }
                    }
                    if (host != null && !host.isEmpty() && !host.startsWith("127.")) {
                        toast("未发现，沿用上次：" + host);
                    } else if (silentIfFail) {
                        setHost("127.0.0.1");
                        toast("未找到电脑，先走 USB");
                    } else {
                        toast("没找到电脑，确认电脑端已启动、同一 Wi-Fi");
                    }
                } catch (Exception e) {
                    toast("发现失败：" + e.getMessage());
                } finally {
                    if (ds != null) ds.close();
                }
            }
        }, "discovery").start();
    }

    // ---------------- 录音推流 ----------------

    private boolean beginTalk() {
        if (running) return true;
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, PERM_REQ);
            return false;
        }
        if (host == null || host.isEmpty()) {
            toast("还没有电脑地址，长按右上角「设置」重新寻找");
            return false;
        }
        acquireWifiLock();
        running = true;
        sentBytes = 0;
        acked = false;
        if (host.startsWith("127.")) {
            stream = new TcpStream(host);
        } else {
            stream = new UdpStream(host);
        }
        stream.start();
        return true;
    }

    private void endTalk() {
        if (!running) return;
        running = false;
    }

    private void acquireWifiLock() {
        if (wifiLock != null && wifiLock.isHeld()) return;
        try {
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            wifiLock = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "watchmic:stream");
            wifiLock.setReferenceCounted(false);
            wifiLock.acquire();
        } catch (Exception ignored) {
        }
    }

    private void releaseWifiLock() {
        try {
            if (wifiLock != null && wifiLock.isHeld()) wifiLock.release();
        } catch (Exception ignored) {
        }
    }

    private void vibrate(int ms) {
        try {
            android.os.Vibrator v = (android.os.Vibrator) getSystemService(Context.VIBRATOR_SERVICE);
            if (v != null) v.vibrate(ms);
        } catch (Exception ignored) {
        }
    }

    private AudioRecord openMic() {
        int minBuf = AudioRecord.getMinBufferSize(SAMPLE_RATE,
                AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
        int bufSize = Math.max(minBuf * 2, FRAME_BYTES * 4);
        AudioRecord rec = new AudioRecord(MediaRecorder.AudioSource.MIC, SAMPLE_RATE,
                AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, bufSize);
        if (rec.getState() != AudioRecord.STATE_INITIALIZED) {
            rec.release();
            return null;
        }
        return rec;
    }

    /** 无线：UDP 每包 20ms，序号供电脑端重排，包尾捎带上一帧做前向冗余。 */
    private class UdpStream extends Thread {
        private final String target;

        UdpStream(String target) {
            super("watchmic-udp");
            this.target = target;
        }

        @Override
        public void run() {
            DatagramSocket ds = null;
            AudioRecord rec = null;
            Thread ackThread = null;
            try {
                ds = new DatagramSocket();
                ds.setSendBufferSize(64 * 1024);
                final DatagramSocket s = ds;
                final InetAddress dst = InetAddress.getByName(target);

                ackThread = new Thread(new Runnable() {
                    @Override
                    public void run() {
                        byte[] b = new byte[32];
                        DatagramPacket p = new DatagramPacket(b, b.length);
                        while (running) {
                            try {
                                s.setSoTimeout(300);
                                s.receive(p);
                                String m = new String(p.getData(), 0, p.getLength(), "US-ASCII");
                                if (m.startsWith("WMOK")) acked = true;
                            } catch (Exception ignored) {
                            }
                        }
                    }
                }, "watchmic-ack");
                ackThread.setDaemon(true);
                ackThread.start();

                rec = openMic();
                if (rec == null) {
                    toast("麦克风初始化失败");
                    running = false;
                    return;
                }
                rec.startRecording();

                byte[] pcm = new byte[FRAME_BYTES];
                byte[] prev = null;
                byte[] pkt = new byte[HDR + FRAME_BYTES * 2];
                System.arraycopy(MAGIC_DATA, 0, pkt, 0, 4);
                int seq = 0;
                while (running) {
                    int got = 0;
                    while (got < FRAME_BYTES && running) {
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
                    putInt(pkt, 4, seq++);
                    putInt(pkt, 8, SAMPLE_RATE);
                    try {
                        ds.send(new DatagramPacket(pkt, HDR + off + got, dst, PORT));
                    } catch (Exception ignored) {
                    }
                    if (prev == null) prev = new byte[FRAME_BYTES];
                    System.arraycopy(pcm, 0, prev, 0, got);
                    if (got < FRAME_BYTES) {
                        java.util.Arrays.fill(prev, got, FRAME_BYTES, (byte) 0);
                    }
                    sentBytes += got;
                }
                byte[] end = new byte[HDR];
                System.arraycopy(MAGIC_END, 0, end, 0, 4);
                putInt(end, 4, seq);
                putInt(end, 8, SAMPLE_RATE);
                for (int i = 0; i < 3; i++) {
                    try {
                        ds.send(new DatagramPacket(end, HDR, dst, PORT));
                    } catch (Exception ignored) {
                    }
                }
            } catch (Exception e) {
                toast("推流中断：" + e.getClass().getSimpleName());
            } finally {
                running = false;
                try {
                    if (rec != null) {
                        rec.stop();
                        rec.release();
                    }
                } catch (Exception ignored) {
                }
                try {
                    if (ds != null) ds.close();
                } catch (Exception ignored) {
                }
                releaseWifiLock();
                if (ackThread != null) ackThread.interrupt();
            }
        }
    }

    /** USB：走 adb reverse 的 TCP 通道。 */
    private class TcpStream extends Thread {
        private final String target;

        TcpStream(String target) {
            super("watchmic-tcp");
            this.target = target;
        }

        @Override
        public void run() {
            Socket sock = null;
            AudioRecord rec = null;
            try {
                sock = new Socket();
                sock.connect(new InetSocketAddress(target, PORT), 4000);
                sock.setTcpNoDelay(true);
                OutputStream os = sock.getOutputStream();
                os.write(("RATE " + SAMPLE_RATE + " CH 1 BITS 16\n").getBytes("US-ASCII"));
                os.flush();
                acked = true;

                rec = openMic();
                if (rec == null) {
                    toast("麦克风初始化失败");
                    running = false;
                    return;
                }
                rec.startRecording();
                byte[] buf = new byte[FRAME_BYTES];
                while (running) {
                    int n = rec.read(buf, 0, buf.length);
                    if (n > 0) {
                        os.write(buf, 0, n);
                        sentBytes += n;
                    }
                }
                os.flush();
            } catch (Exception e) {
                toast("推流中断：" + e.getClass().getSimpleName());
            } finally {
                running = false;
                try {
                    if (rec != null) {
                        rec.stop();
                        rec.release();
                    }
                } catch (Exception ignored) {
                }
                try {
                    if (sock != null) sock.close();
                } catch (Exception ignored) {
                }
                releaseWifiLock();
            }
        }
    }

    private static void putInt(byte[] b, int off, int v) {
        b[off] = (byte) ((v >> 24) & 0xff);
        b[off + 1] = (byte) ((v >> 16) & 0xff);
        b[off + 2] = (byte) ((v >> 8) & 0xff);
        b[off + 3] = (byte) (v & 0xff);
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] perms, int[] res) {
        if (code == PERM_REQ) {
            toast(res.length > 0 && res[0] == PackageManager.PERMISSION_GRANTED
                    ? "已授权，按住麦克风说话" : "没有麦克风权限，无法录音");
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (running) {
            if (pad != null && pad.isTalking()) sendCtrl(OP_TALK_OFF, 0, 0);
            endTalk();
            setRecUi(false);
        }
    }

    @Override
    protected void onDestroy() {
        ctrlExec.shutdownNow();
        try {
            if (ctrlSock != null) ctrlSock.close();
        } catch (Exception ignored) {
        }
        super.onDestroy();
    }
}
