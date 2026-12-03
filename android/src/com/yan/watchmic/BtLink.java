package com.yan.watchmic;

import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothSocket;
import android.content.Context;
import android.net.wifi.WifiManager;
import android.net.wifi.WifiNetworkSuggestion;
import android.os.Build;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;

/**
 * 蓝牙「递钥匙」：手表和电脑配对之后，连上电脑开的 RFCOMM 通道，
 * 把「Wi-Fi 名 + 密码 + 电脑 IP」收下来，然后自动把网络存进去。
 *
 * 为什么要这么绕：Wi-Fi 是鸡生蛋——手表要连上电脑所在的 Wi-Fi 才能收到配置，
 * 可它连不上才需要配置。蓝牙不依赖网络，正好当另一条边路。
 *
 * 电脑那边（netshare.py）是 Windows 的 RFCOMM 服务端，它不会发布 SDP 记录，
 * 所以这里不能用 createRfcommSocketToServiceRecord(UUID)，只能按固定通道号连，
 * 见 CHANNELS。两边顺序一致，谁先绑上算谁的。
 */
public class BtLink {

    private static final String TAG = "watchmic-bt";
    private static final int[] CHANNELS = {12, 11, 13, 14, 5, 6, 7, 8, 9, 17};

    public interface Callback {
        /** 收到电脑发来的配置。psk 可能为空（开放网络）。 */
        void onConfig(String host, int port, String ssid, String psk);

        /** 进度提示，给界面显示一句话。 */
        void onState(String text);
    }

    private static volatile boolean busy = false;
    private static volatile long startedAt = 0L;

    /** 后台跑一次同步，不阻塞界面。 */
    public static void sync(final Context ctx, final Callback cb) {
        long now = android.os.SystemClock.elapsedRealtime();
        // 上一轮要是被蓝牙栈卡死，40 秒后也放行，免得永远同步不了
        if (busy && now - startedAt < 40000L) {
            return;
        }
        busy = true;
        startedAt = now;
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    doSync(ctx.getApplicationContext(), cb);
                } catch (Throwable t) {
                    Log.w(TAG, "sync failed", t);
                    cb.onState("蓝牙同步失败");
                } finally {
                    busy = false;
                }
            }
        }, "bt-sync").start();
    }

    private static void doSync(Context ctx, Callback cb) {
        BluetoothAdapter ad;
        try {
            ad = BluetoothAdapter.getDefaultAdapter();
        } catch (Throwable t) {
            cb.onState("这台设备没有蓝牙");
            return;
        }
        if (ad == null) {
            cb.onState("这台设备没有蓝牙");
            return;
        }
        if (!ad.isEnabled()) {
            cb.onState("蓝牙没开");
            return;
        }

        Set<BluetoothDevice> bonded;
        try {
            bonded = ad.getBondedDevices();
        } catch (Throwable t) {
            cb.onState("读不到配对列表");
            return;
        }
        if (bonded == null || bonded.isEmpty()) {
            cb.onState("还没和电脑配对");
            return;
        }

        cb.onState("正在连电脑…");
        Log.i(TAG, "配对设备 " + bonded.size() + " 台");

        // 上次连通的电脑排到最前面，免得每次都先在手机上白试十几秒
        final String known = ctx.getSharedPreferences("watchmic", Context.MODE_PRIVATE)
                .getString("bt_pc", "");
        List<BluetoothDevice> order = new ArrayList<BluetoothDevice>();
        for (BluetoothDevice d : bonded) {
            if (d != null && !d.getAddress().equalsIgnoreCase(known)) {
                order.add(d);
            }
        }
        for (BluetoothDevice d : bonded) {
            if (d != null && d.getAddress().equalsIgnoreCase(known)) {
                order.add(0, d);
            }
        }
        long deadline = android.os.SystemClock.elapsedRealtime() + 20000;
        for (BluetoothDevice dev : order) {
            if (dev == null) continue;
            String name;
            try {
                name = dev.getName();
            } catch (Throwable t) {
                name = dev.getAddress();
            }
            Log.i(TAG, "试设备 " + name + " / " + dev.getAddress());
            for (int ch : CHANNELS) {
                if (android.os.SystemClock.elapsedRealtime() > deadline) {
                    cb.onState("蓝牙没找到电脑");
                    return;
                }
                long t0 = android.os.SystemClock.elapsedRealtime();
                BluetoothSocket sock = null;
                try {
                    sock = openSocket(dev, ch);
                    if (sock == null) {
                        continue;
                    }
                    if (!connectWithTimeout(sock, 4500)) {
                        throw new java.io.IOException("connect timeout");
                    }
                    JSONObject cfg = readJson(sock);
                    if (cfg == null || !"watchmic".equals(cfg.optString("app", ""))) {
                        continue;
                    }
                    String host = cfg.optString("host", "");
                    int portNo = cfg.optInt("port", 9000);
                    String ssid = cfg.optString("ssid", "");
                    String psk = cfg.optString("psk", "");
                    String sec = cfg.optString("sec", "wpa2");

                    ack(sock, true);

                    boolean joined = false;
                    if (!ssid.isEmpty()) {
                        joined = suggestWifi(ctx, ssid, psk, "wpa3".equals(sec));
                        Log.i(TAG, "suggest " + ssid + " -> " + joined);
                    }

                    // 电脑走网线时它没连 Wi-Fi，会把自己保存过的一批都发过来。
                    // 一次全加成「网络建议」，系统在扫描到的信号里自己挑一个能连的，
                    // 用不着手表这边做选择——挑中的和电脑网线在同一个路由器就没问题。
                    JSONArray nets = cfg.optJSONArray("networks");
                    int added = 0;
                    if (nets != null) {
                        for (int i = 0; i < nets.length() && added < 12; i++) {
                            JSONObject n = nets.optJSONObject(i);
                            if (n == null) continue;
                            String ns = n.optString("ssid", "");
                            String np = n.optString("psk", "");
                            if (ns.isEmpty() || np.isEmpty() || ns.equals(ssid)) continue;
                            if (suggestWifi(ctx, ns, np, "wpa3".equals(n.optString("sec", "wpa2")))) {
                                added++;
                            }
                        }
                    }
                    if (added > 0) Log.i(TAG, "另外加了 " + added + " 个 Wi-Fi 候选");

                    ctx.getSharedPreferences("watchmic", Context.MODE_PRIVATE)
                            .edit().putString("bt_pc", dev.getAddress()).apply();
                    if (!host.isEmpty()) {
                        cb.onConfig(host, portNo, ssid, psk);
                        if (!ssid.isEmpty()) {
                            cb.onState("已经同步 " + ssid + " · " + host);
                        } else if (added > 0) {
                            cb.onState("网线模式：给了 " + added + " 个 Wi-Fi 候选 · " + host);
                        } else {
                            cb.onState("蓝牙给了电脑地址 " + host);
                        }
                    } else {
                        cb.onState(ssid.isEmpty() ? "电脑没给配置" : "已同步 Wi-Fi " + ssid);
                    }
                    return;
                } catch (Throwable t) {
                    Log.i(TAG, "通道 " + ch + " 失败: " + t);
                } finally {
                    closeAsync(sock);
                }
                // 附近能连的设备，开错了通道也是 1~2 秒就拒；
                // 超过 4 秒基本是对方根本不在附近，别在这个设备上耗了。
                long cost = android.os.SystemClock.elapsedRealtime() - t0;
                if (cost > 4000) {
                    Log.d(TAG, name + " 连不通（" + cost + "ms），跳过");
                    break;
                }
            }
        }
        cb.onState("配对过 " + bonded.size() + " 台，但电脑没应答");
    }

    /**
     * 按固定通道号开 RFCOMM。这两个方法在 SDK 里是 @hide，只能反射调；
     * 先用 insecure（不要鉴权、不弹窗），退回来用普通那个。
     */
    private static BluetoothSocket openSocket(BluetoothDevice dev, int ch) {
        for (String name : new String[]{"createInsecureRfcommSocket", "createRfcommSocket"}) {
            try {
                java.lang.reflect.Method m =
                        BluetoothDevice.class.getMethod(name, int.class);
                Object s = m.invoke(dev, ch);
                if (s instanceof BluetoothSocket) {
                    return (BluetoothSocket) s;
                }
            } catch (Throwable t) {
                Log.d(TAG, name + "(" + ch + ") 不可用: " + t);
            }
        }
        return null;
    }

    /**
     * connect() 在对方不在附近时会僵到二三十秒，把整个同步拖死。
     * 放到子线程里等，超时就从外面把 socket 关掉（close 会把阻塞的 connect 打断）。
     * 注意 close() 自己也可能跟着卡住，所以扔到另一个线程去收，不在这里等。
     */
    private static boolean connectWithTimeout(final BluetoothSocket sock, final long ms) {
        final boolean[] ok = {false};
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    sock.connect();
                    ok[0] = true;
                } catch (Throwable ignored) {
                }
            }
        }, "bt-connect");
        t.setDaemon(true);
        t.start();
        try {
            t.join(ms);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        if (!ok[0]) {
            closeAsync(sock);
        }
        return ok[0];
    }

    /** close() 在连接还挂着的时候会跟着卡住，一律扔到别的线程去收。 */
    private static void closeAsync(final BluetoothSocket sock) {
        if (sock == null) {
            return;
        }
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    sock.close();
                } catch (Throwable ignored) {
                }
            }
        }, "bt-closer");
        t.setDaemon(true);
        t.start();
    }

    /**
     * 读一行 JSON。这里绝不能直接 stream.read()：连上的是别的设备的服务
     * （手机上好几个 RFCOMM 服务是常开的），它不会主动说话，read 会一直挂着。
     * 所以按 available() 轮询，到点就走。
     */
    private static JSONObject readJson(BluetoothSocket sock) {
        try {
            InputStream in = sock.getInputStream();
            java.io.ByteArrayOutputStream buf = new java.io.ByteArrayOutputStream();
            long deadline = android.os.SystemClock.elapsedRealtime() + 1600;
            while (android.os.SystemClock.elapsedRealtime() < deadline) {
                int avail = in.available();
                if (avail > 0) {
                    byte[] tmp = new byte[Math.min(avail, 512)];
                    int r = in.read(tmp, 0, tmp.length);
                    if (r > 0) {
                        buf.write(tmp, 0, r);
                        if (buf.toString("UTF-8").indexOf('\n') >= 0) {
                            break;
                        }
                    }
                } else {
                    try {
                        Thread.sleep(40);
                    } catch (InterruptedException e) {
                        return null;
                    }
                }
            }
            String s = buf.toString("UTF-8").trim();
            int cut = s.indexOf('\n');
            if (cut > 0) {
                s = s.substring(0, cut).trim();
            }
            if (!s.startsWith("{")) {
                return null;
            }
            return new JSONObject(s);
        } catch (Throwable t) {
            return null;
        }
    }

    private static void ack(BluetoothSocket sock, boolean ok) {
        try {
            OutputStream out = sock.getOutputStream();
            out.write(("{\"ok\":" + ok + "}\n").getBytes("UTF-8"));
            out.flush();
        } catch (Throwable ignored) {
        }
    }

    /**
     * 把网络作为"建议"交给系统，之后它自己会连、也会记住。
     * 手表没有 root，改不了 WifiConfiguration；API 29 起这条路才是给第三方开的。
     */
    private static boolean suggestWifi(Context ctx, String ssid, String psk, boolean wpa3) {
        if (Build.VERSION.SDK_INT < 29) {
            return false;
        }
        try {
            WifiManager wm = (WifiManager) ctx.getSystemService(Context.WIFI_SERVICE);
            if (wm == null) return false;
            WifiNetworkSuggestion.Builder b = new WifiNetworkSuggestion.Builder().setSsid(ssid);
            if (psk != null && !psk.isEmpty()) {
                // 不设密钥就是不设密钥——开放式网络本身就不用密码
                if (wpa3) {
                    b.setWpa3Passphrase(psk);
                } else {
                    b.setWpa2Passphrase(psk);
                }
            }
            List<WifiNetworkSuggestion> list = new ArrayList<WifiNetworkSuggestion>();
            list.add(b.build());
            int r = wm.addNetworkSuggestions(list);
            return r == WifiManager.STATUS_NETWORK_SUGGESTIONS_SUCCESS;
        } catch (Throwable t) {
            Log.w(TAG, "suggestWifi", t);
            return false;
        }
    }
}
