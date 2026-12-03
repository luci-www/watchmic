package com.yan.watchmic.phone;

import android.app.Activity;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.WindowManager;

/**
 * 腕麦 · 手机版。
 *
 * 手机当电脑的无线麦克风 + 触控板，走局域网 UDP，协议与手表端一致，
 * 电脑端不需要改动。
 */
public class MainActivity extends Activity implements UiView.Handler, Link.Cb {

    private static final int PERM_MIC = 7;
    private static final String SP = "watchmic_phone";

    private UiView ui;
    private Link link;
    private SharedPreferences sp;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        if (Build.VERSION.SDK_INT >= 21) {
            getWindow().setStatusBarColor(0xFFFDFFFE);
            getWindow().setNavigationBarColor(0xFFE4F1EB);
            getWindow().getDecorView().setSystemUiVisibility(
                    View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
        }

        sp = getSharedPreferences(SP, Context.MODE_PRIVATE);
        ui = new UiView(this);
        ui.setHandler(this);
        ui.holdMode = sp.getBoolean("hold", true);
        ui.haptic = sp.getBoolean("haptic", true);
        ui.lockKeys = sp.getBoolean("lock", true);
        ui.edgeScroll = sp.getBoolean("edge", true);
        setContentView(ui);

        link = new Link(this);
        String last = sp.getString("host", "");
        if (!last.isEmpty()) {
            link.setHost(last);
            ui.setHost(last);
        }
        ui.setStatus("正在寻找电脑…", true);
        link.discover();

        if (checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO}, PERM_MIC);
        }
        refreshDiag();
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] p, int[] r) {
        if (code == PERM_MIC && (r.length == 0 || r[0] != PackageManager.PERMISSION_GRANTED)) {
            ui.setStatus("没有麦克风权限，无法录音", false);
        }
    }

    @Override
    protected void onDestroy() {
        if (link != null) link.shutdown();
        super.onDestroy();
    }

    // ---------------------------------------------------------------- Link 回调

    @Override
    public void onHost(final String ip) {
        runOnUiThread(() -> {
            ui.setHost(ip);
            ui.setStatus("已连接 " + ip, false);
            sp.edit().putString("host", ip).apply();
        });
    }

    @Override
    public void onState(final String text) {
        runOnUiThread(() -> {
            ui.setStatus(text, false);
            refreshDiag();
        });
    }

    /** 本机在 Wi-Fi 上的 IPv4，排查时最关键的一条信息。 */
    private String localIp() {
        try {
            java.util.Enumeration<java.net.NetworkInterface> ifs =
                    java.net.NetworkInterface.getNetworkInterfaces();
            while (ifs.hasMoreElements()) {
                java.net.NetworkInterface ni = ifs.nextElement();
                if (!ni.isUp() || ni.isLoopback()) continue;
                java.util.Enumeration<java.net.InetAddress> as = ni.getInetAddresses();
                while (as.hasMoreElements()) {
                    java.net.InetAddress a = as.nextElement();
                    if (a instanceof java.net.Inet4Address && !a.isLoopbackAddress()) {
                        return a.getHostAddress();
                    }
                }
            }
        } catch (Exception ignored) {
        }
        return "没有 IP";
    }

    private void refreshDiag() {
        if (link == null) return;
        String reply = link.lastReply;
        ui.setDiag("本机 " + localIp() + " · 已发 " + link.sendCount + " 包 · "
                + (reply.isEmpty() ? "无回复" : reply));
    }

    @Override
    public void onLevel(final float rms) {
        ui.setLevel(rms);
    }

    @Override
    public void onTalking(final boolean on) {
        runOnUiThread(() -> ui.setTalking(on));
    }

    // ---------------------------------------------------------------- UiView 回调

    @Override
    public void onTalkStart() {
        if (checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO}, PERM_MIC);
            ui.setStatus("先允许录音权限", false);
            return;
        }
        if (!link.connected()) {
            ui.setStatus("还没找到电脑，点一下触控板重试", true);
            link.discover();
            return;
        }
        ui.setTalking(true);
        link.talkStart();
    }

    @Override
    public void onTalkStop() {
        ui.setTalking(false);
        link.talkStop();
    }

    @Override
    public void onCtrl(int op, int dx, int dy) {
        link.ctrl(op, dx, dy);
    }

    @Override
    public void onRediscover() {
        link.shutdown();
        link = new Link(this);
        ui.setStatus("正在寻找电脑…", true);
        ui.setHost("");
        link.discover();
    }

    @Override
    public void onManualIp() {
        final android.widget.EditText et = new android.widget.EditText(this);
        et.setInputType(android.text.InputType.TYPE_CLASS_TEXT);
        et.setHint("例如 192.168.1.17");
        String cur = sp.getString("host", "");
        if (!cur.isEmpty()) et.setText(cur);
        new android.app.AlertDialog.Builder(this)
                .setTitle("电脑的 IP")
                .setMessage("在电脑上：托盘右键 → 连接自检，窗口里能看到 IP。")
                .setView(et)
                .setPositiveButton("连接", (d, w) -> {
                    String v = et.getText().toString().trim();
                    if (v.isEmpty()) return;
                    link.shutdown();
                    link = new Link(this);
                    link.setHost(v);
                    ui.setHost(v);
                    ui.setStatus("已指定 " + v, false);
                    sp.edit().putString("host", v).apply();
                })
                .setNegativeButton("取消", null)
                .show();
    }

    @Override
    public void onPrefChanged(String key, boolean value) {
        String k = key;
        if ("lock".equals(key)) k = "lock";
        sp.edit().putBoolean(k, value).apply();
    }
}
