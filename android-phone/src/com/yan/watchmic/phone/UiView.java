package com.yan.watchmic.phone;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.graphics.Shader;
import android.graphics.Typeface;
import android.os.SystemClock;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.View;

/**
 * 整个手机界面都画在这一个 View 里：主界面（触控板 + 三键）、设置页、未连接态。
 *
 * 不依赖 AndroidX / Compose，纯 Canvas + Path，尺寸按屏幕等比推算，
 * 因此 aapt2 + javac + d8 就能打出包，不需要 Gradle。
 */
public class UiView extends View {

    public static final int MODE_MAIN = 0, MODE_SETTINGS = 1;

    public interface Handler {
        void onTalkStart();

        void onTalkStop();

        void onCtrl(int op, int dx, int dy);

        void onRediscover();

        void onManualIp();

        void onPrefChanged(String key, boolean value);
    }

    // ---- 配色（与设计稿一致）
    private static final int C_BG_TOP = 0xFFFDFFFE;
    private static final int C_BG_MID = 0xFFEFF8F3;
    private static final int C_BG_BOT = 0xFFE4F1EB;
    private static final int C_TEXT = 0xFF16261F;
    private static final int C_SUB = 0xFF5C6F68;
    private static final int C_MUTED = 0xFF8A9C95;
    private static final int C_ACCENT = 0xFF3FAF8E;
    private static final int C_ACCENT_DEEP = 0xFF2C8F76;
    private static final int C_SOFT = 0xFFE8F5F0;
    private static final int C_REC = 0xFFD85A30;
    private static final int C_REC_DEEP = 0xFFC24A24;
    private static final int C_LINE = 0x1F3FAF8E;

    private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint tp = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path path = new Path();

    private float w, h, dp, sb;      // 宽、高、density、状态栏高度

    // 几何
    private final RectF padR = new RectF();
    private final RectF micR = new RectF();
    private final RectF backR = new RectF();
    private final RectF enterR = new RectF();
    private final RectF gearR = new RectF();
    private final RectF segHold = new RectF();
    private final RectF segTap = new RectF();
    private final RectF togHaptic = new RectF();
    private final RectF togLock = new RectF();
    private final RectF togEdge = new RectF();
    private final RectF btnFind = new RectF();
    private final RectF btnManual = new RectF();
    private final RectF backArrow = new RectF();

    // 状态
    private int mode = MODE_MAIN;
    private String host = "";
    private String stateText = "正在寻找电脑…";
    private boolean searching = true;
    private boolean talking;
    private float level;
    private long talkAt;

    // 偏好
    public boolean holdMode = true;
    public boolean haptic = true;
    public boolean lockKeys = true;
    public boolean edgeScroll = true;

    private Handler handler;

    // 手势
    private float downX, downY, lastX, lastY;
    private boolean dragging, mine, inPad, inEdge;
    private long lastTapAt;
    private float tapX, tapY;
    private RectF pressedKey;

    public UiView(Context c) {
        super(c);
        dp = c.getResources().getDisplayMetrics().density;
        int id = c.getResources().getIdentifier("status_bar_height", "dimen", "android");
        sb = id > 0 ? c.getResources().getDimensionPixelSize(id) : 24 * dp;
        tp.setTypeface(Typeface.create("sans-serif", Typeface.NORMAL));
    }

    public void setHandler(Handler h) {
        this.handler = h;
    }

    public void setStatus(String text, boolean searching) {
        this.stateText = text;
        this.searching = searching;
        invalidate();
    }

    public void setHost(String ip) {
        this.host = ip == null ? "" : ip;
        this.searching = false;
        invalidate();
    }

    public void setLevel(float v) {
        this.level = v;
        invalidate();
    }

    public void setTalking(boolean on) {
        this.talking = on;
        if (on) talkAt = SystemClock.elapsedRealtime();
        invalidate();
    }

    public int mode() {
        return mode;
    }

    public void toMain() {
        mode = MODE_MAIN;
        invalidate();
    }

    private String diagText = "";

    public void setDiag(String text) {
        this.diagText = text == null ? "" : text;
        invalidate();
    }

    // ---------------------------------------------------------------- 尺寸

    @Override
    protected void onSizeChanged(int ww, int hh, int ow, int oh) {
        w = ww;
        h = hh;
        float m = 18 * dp;
        float top = sb + 92 * dp;
        float dockH = 96 * dp;
        padR.set(m, top, w - m, h - dockH - 14 * dp);

        // 左右是文字按钮，横向比正方形更合手，也才放得下两个字
        float kw = 64 * dp, kh = 56 * dp, gap = 14 * dp;
        float micH = 76 * dp;
        float by = h - 30 * dp - micH;
        float ky = by + (micH - kh) / 2;
        backR.set(22 * dp, ky, 22 * dp + kw, ky + kh);
        enterR.set(w - 22 * dp - kw, ky, w - 22 * dp, ky + kh);
        micR.set(backR.right + gap, by, enterR.left - gap, by + micH);

        gearR.set(w - 22 * dp - 34 * dp, sb + 16 * dp, w - 22 * dp, sb + 50 * dp);
    }

    // ---------------------------------------------------------------- 绘制

    @Override
    protected void onDraw(Canvas c) {
        c.drawRect(0, 0, w, h, gradient());
        if (mode == MODE_SETTINGS) {
            drawSettings(c);
        } else {
            drawMain(c);
        }
    }

    private Paint bgPaint;

    private Paint gradient() {
        if (bgPaint == null) {
            bgPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
            bgPaint.setShader(new LinearGradient(0, 0, w * 0.3f, h,
                    new int[]{C_BG_TOP, C_BG_MID, C_BG_BOT},
                    new float[]{0f, 0.58f, 1f}, Shader.TileMode.CLAMP));
        }
        return bgPaint;
    }

    private void drawMain(Canvas c) {
        // 顶部
        text(c, 26 * dp, sb + 30 * dp, "腕麦", 19, C_TEXT, true);
        // 状态文字右边界要避开齿轮，否则两者会叠在一起
        float rightLimit = gearR.left - 10 * dp;
        String conn = searching ? "未连接" : "已连接";
        p.setColor(searching ? 0xFFB9C6C2 : C_ACCENT);
        tp.setColor(searching ? C_MUTED : C_SUB);
        tp.setTextSize(12.5f * dp);
        float tw = tp.measureText(conn);
        c.drawText(conn, rightLimit - tw, sb + 29 * dp, tp);
        c.drawCircle(rightLimit - tw - 12 * dp, sb + 24.5f * dp, 4 * dp, p);

        String sub = host.isEmpty()
                ? "手机和电脑要在同一个 Wi-Fi 下"
                : host + " · 同一 Wi-Fi";
        tp.setColor(C_MUTED);
        tp.setTextSize(12 * dp);
        c.drawText(sub, 26 * dp, sb + 50 * dp, tp);

        // 齿轮
        p.setStyle(Paint.Style.FILL);
        p.setColor(0xB8FFFFFF);
        c.drawCircle(gearR.centerX(), gearR.centerY(), gearR.width() / 2, p);
        p.setStyle(Paint.Style.STROKE);
        p.setStrokeWidth(1);
        p.setColor(0x2E3FAF8E);
        c.drawCircle(gearR.centerX(), gearR.centerY(), gearR.width() / 2 - 0.5f, p);
        p.setStyle(Paint.Style.FILL);
        textC(c, gearR.centerX(), gearR.centerY() + 5 * dp, "⚙", 15, C_ACCENT_DEEP, false);

        // 触控板 / 空态：按有没有拿到电脑地址决定，而不是按 searching 标志
        if (host.isEmpty()) {
            drawEmpty(c);
        } else {
            drawPad(c);
        }

        // 底部三键
        drawKey(c, backR, Link.OP_BACK, "back");
        drawKey(c, enterR, Link.OP_ENTER, "enter");
        drawMic(c);

        if (talking) {
            postInvalidateDelayed(90);
        }
    }

    private void drawPad(Canvas c) {
        p.setColor(Color.WHITE);
        c.drawRoundRect(padR, 26 * dp, 26 * dp, p);
        p.setStyle(Paint.Style.STROKE);
        p.setStrokeWidth(1);
        p.setColor(talking ? 0x47D85A30 : C_LINE);
        c.drawRoundRect(padR, 26 * dp, 26 * dp, p);
        p.setStyle(Paint.Style.FILL);

        // 点阵
        p.setColor(0x0B1E2E29);
        float step = 26 * dp, r = 1.1f * dp;
        for (float y = padR.top + step; y < padR.bottom; y += step) {
            for (float x = padR.left + step; x < padR.right; x += step) {
                c.drawCircle(x, y, r, p);
            }
        }

        float cx = padR.centerX(), cy = padR.centerY();
        int crossColor = talking ? C_REC : C_ACCENT;
        p.setColor(crossColor);
        p.setAlpha(talking ? 140 : 120);
        c.drawRect(cx - 1 * dp, cy - 27 * dp, cx + 1 * dp, cy + 27 * dp, p);
        c.drawRect(cx - 27 * dp, cy - 1 * dp, cx + 27 * dp, cy + 1 * dp, p);
        p.setAlpha(255);

        textC(c, cx, cy + 52 * dp,
                talking ? "触控已锁定 · 松手后恢复" : "滑动移动光标 · 双击左键",
                12.5f, talking ? C_REC : 0xFF93A69F, false);

        textC(c, cx, padR.bottom - 22 * dp,
                talking ? "两侧按键已锁定，防误触" : "右边缘上下滑动 → 滚轮",
                11.5f, talking ? C_REC : 0xFFA8B8B2, false);
    }

    private void drawEmpty(Canvas c) {
        p.setColor(Color.WHITE);
        c.drawRoundRect(padR, 26 * dp, 26 * dp, p);
        p.setStyle(Paint.Style.STROKE);
        p.setStrokeWidth(1);
        p.setColor(C_LINE);
        c.drawRoundRect(padR, 26 * dp, 26 * dp, p);
        p.setStyle(Paint.Style.FILL);

        float cx = padR.centerX();
        float cy = padR.centerY();

        p.setColor(0xFFFFF4E8);
        RectF ic = new RectF(cx - 31 * dp, cy - 96 * dp, cx + 31 * dp, cy - 34 * dp);
        c.drawRoundRect(ic, 20 * dp, 20 * dp, p);
        textC(c, cx, cy - 58 * dp, "📶", 27, 0xFFBA7517, false);

        textC(c, cx, cy - 6 * dp, "还没找到电脑", 15.5f, C_TEXT, true);
        textC(c, cx, cy + 18 * dp, "手机和电脑必须在同一个 Wi-Fi 下", 12.5f, C_MUTED, false);

        RectF box = new RectF(cx - 140 * dp, cy + 38 * dp, cx + 140 * dp, cy + 128 * dp);
        p.setColor(0xFFF7FBF9);
        c.drawRoundRect(box, 14 * dp, 14 * dp, p);
        String[] steps = {"1. 确认电脑上的腕麦正在运行",
                "2. 手机连上同一个 Wi-Fi",
                "3. 点下面的麦克风键重试"};
        tp.setTextSize(12.5f * dp);
        tp.setColor(C_SUB);
        for (int i = 0; i < steps.length; i++) {
            c.drawText(steps[i], box.left + 16 * dp, box.top + (26 + i * 26) * dp, tp);
        }

        if (!diagText.isEmpty()) {
            textC(c, cx, box.bottom + 28 * dp, diagText, 11f, 0xFF8A9C95, false);
        }
    }

    private void drawKey(Canvas c, RectF r, int op, String kind) {
        boolean locked = talking && lockKeys;
        boolean pressed = pressedKey == r;

        c.save();
        c.scale(pressed ? 0.9f : 1f, pressed ? 0.9f : 1f, r.centerX(), r.centerY());

        p.setColor(locked ? 0x14E2F2EC : (pressed ? 0xFFD2EBE2 : 0xFFE2F2EC));
        c.drawRoundRect(r, 18 * dp, 18 * dp, p);

        // 用中文而不是图标：手表端一直这么做，两字比任何抽象符号都直观，
        // 也不用再纠结图标和中间那个大按钮谁重谁轻。
        textC(c, r.centerX(), r.centerY() + 5.5f * dp,
                "back".equals(kind) ? "删除" : "回车",
                16f, locked ? 0x402C8F76 : C_ACCENT_DEEP, true);

        c.restore();
    }

    private void drawMic(Canvas c) {
        boolean rec = talking;
        boolean pressed = pressedKey == micR;
        float scale = pressed ? 0.97f : 1f;

        c.save();
        c.scale(scale, scale, micR.centerX(), micR.centerY());

        // 阴影 + 主体
        LinearGradient g = new LinearGradient(micR.left, micR.top, micR.right, micR.bottom,
                rec ? C_REC : C_ACCENT, rec ? C_REC_DEEP : C_ACCENT_DEEP, Shader.TileMode.CLAMP);
        p.setShader(g);
        c.drawRoundRect(micR, 26 * dp, 26 * dp, p);
        p.setShader(null);

        float cx = micR.centerX();
        if (rec) {
            // 波形
            float baseY = micR.centerY() - 8 * dp;
            long t = SystemClock.elapsedRealtime() - talkAt;
            for (int i = 0; i < 6; i++) {
                float amp = (float) (0.35 + 0.65 * Math.abs(Math.sin(t / 180.0 + i * 0.7)));
                amp = Math.max(amp * Math.max(0.25f, level), 0.18f);
                float bh = 16 * dp * amp;
                float x = cx + (i - 2.5f) * 6 * dp;
                p.setColor(0xEEFFFFFF);
                c.drawRoundRect(new RectF(x - 1.5f * dp, baseY - bh / 2,
                        x + 1.5f * dp, baseY + bh / 2), 1.5f * dp, 1.5f * dp, p);
            }
            long sec = ((SystemClock.elapsedRealtime() - talkAt) / 1000);
            textC(c, cx, micR.centerY() + 18 * dp,
                    String.format("录音中 0:%02d", sec), 13.5f, Color.WHITE, true);
        } else {
            textC(c, cx, micR.centerY() - 4 * dp,
                    holdMode ? "按住说话" : "点一下", 15.5f, Color.WHITE, true);
            textC(c, cx, micR.centerY() + 15 * dp,
                    holdMode ? "松手后自动转文字" : "再点一下结束", 10.5f, 0xE6FFFFFF, false);
        }
        c.restore();

        if (talking) {
            postInvalidateDelayed(60);
        }
    }

    // ---------------------------------------------------------------- 设置页

    private void drawSettings(Canvas c) {
        text(c, 20 * dp, sb + 44 * dp, "‹", 26, C_ACCENT_DEEP, false);
        backArrow.set(12 * dp, sb + 16 * dp, 56 * dp, sb + 56 * dp);
        text(c, 56 * dp, sb + 42 * dp, "设置", 17, C_TEXT, true);

        float m = 18 * dp;
        float y = sb + 78 * dp;
        float cw = w - m * 2;

        // 说话方式
        y = group(c, m, y, cw, 108 * dp);
        label(c, m + 16 * dp, y - 108 * dp + 30 * dp, "说话方式");
        RectF segAll = new RectF(m + 16 * dp, y - 108 * dp + 42 * dp,
                m + cw - 16 * dp, y - 108 * dp + 92 * dp);
        p.setColor(0xFFEAF3F0);
        c.drawRoundRect(segAll, 13 * dp, 13 * dp, p);
        float halfW = (segAll.width() - 8 * dp) / 2;
        segHold.set(segAll.left + 4 * dp, segAll.top + 4 * dp,
                segAll.left + 4 * dp + halfW, segAll.bottom - 4 * dp);
        segTap.set(segHold.right + 0, segAll.top + 4 * dp,
                segAll.right - 4 * dp, segAll.bottom - 4 * dp);
        segCell(c, segHold, "按住说话", holdMode);
        segCell(c, segTap, "点一下", !holdMode);
        text(c, m + 16 * dp, y - 4 * dp,
                holdMode ? "按住时说话，松手结束。适合短句。"
                        : "点一下开始，再点一下结束。适合长句。", 11.5f, C_MUTED, false);

        // 开关组
        y += 14 * dp;
        float gh = 3 * 58 * dp + 20 * dp;
        group(c, m, y, cw, gh);
        float ry = y + 34 * dp;
        togHaptic.set(w - m - 16 * dp - 46 * dp, ry - 13 * dp, w - m - 16 * dp, ry + 14 * dp);
        rowToggle(c, m, ry, "震动反馈", togHaptic, haptic);
        ry += 58 * dp;
        togLock.set(togHaptic.left, ry - 13 * dp, togHaptic.right, ry + 14 * dp);
        rowToggle(c, m, ry, "防误触", togLock, lockKeys);
        ry += 58 * dp;
        togEdge.set(togHaptic.left, ry - 13 * dp, togHaptic.right, ry + 14 * dp);
        rowToggle(c, m, ry, "右边缘滚轮", togEdge, edgeScroll);

        // 电脑
        y += gh + 14 * dp;
        group(c, m, y, cw, 168 * dp);
        tp.setTextSize(14 * dp);
        tp.setColor(0xFF2B3B35);
        c.drawText("电脑", m + 16 * dp, y + 34 * dp, tp);
        String ip = host.isEmpty() ? "未连接" : host;
        tp.setColor(C_MUTED);
        tp.setTextSize(13 * dp);
        c.drawText(ip, w - m - 16 * dp - tp.measureText(ip), y + 34 * dp, tp);

        btnFind.set(m + 16 * dp, y + 48 * dp, w - m - 16 * dp, y + 92 * dp);
        p.setColor(pressedKey == btnFind ? 0xFFD2EBE2 : C_SOFT);
        c.drawRoundRect(btnFind, 13 * dp, 13 * dp, p);
        textC(c, btnFind.centerX(), btnFind.centerY() + 5 * dp, "重新寻找电脑", 13.5f, C_ACCENT_DEEP, true);

        btnManual.set(m + 16 * dp, y + 100 * dp, w - m - 16 * dp, y + 144 * dp);
        p.setColor(pressedKey == btnManual ? 0xFFD2EBE2 : 0xFFF4F8F6);
        c.drawRoundRect(btnManual, 13 * dp, 13 * dp, p);
        textC(c, btnManual.centerX(), btnManual.centerY() + 5 * dp, "手动输入电脑 IP", 13.5f, C_SUB, false);
    }

    private float group(Canvas c, float x, float y, float ww, float hh) {
        p.setColor(Color.WHITE);
        c.drawRoundRect(new RectF(x, y, x + ww, y + hh), 20 * dp, 20 * dp, p);
        p.setStyle(Paint.Style.STROKE);
        p.setStrokeWidth(1);
        p.setColor(0x143FAF8E);
        c.drawRoundRect(new RectF(x, y, x + ww, y + hh), 20 * dp, 20 * dp, p);
        p.setStyle(Paint.Style.FILL);
        return y + hh;
    }

    private void segCell(Canvas c, RectF r, String label, boolean on) {
        if (on) {
            p.setColor(Color.WHITE);
            c.drawRoundRect(r, 10 * dp, 10 * dp, p);
        }
        textC(c, r.centerX(), r.centerY() + 5 * dp, label, 13.5f,
                on ? C_ACCENT_DEEP : C_SUB, on);
    }

    private void rowToggle(Canvas c, float m, float y, String label, RectF r, boolean on) {
        text(c, m + 16 * dp, y + 5 * dp, label, 14, 0xFF2B3B35, false);
        p.setColor(on ? C_ACCENT : 0xFFD8E6E0);
        c.drawRoundRect(new RectF(r.left, y - 13 * dp, r.right, y + 14 * dp), 999, 999, p);
        p.setColor(Color.WHITE);
        float kx = on ? r.right - 13.5f * dp : r.left + 13.5f * dp;
        c.drawCircle(kx, y + 0.5f * dp, 11 * dp, p);
    }

    // ---------------------------------------------------------------- 触摸

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        float x = e.getX(), y = e.getY();
        int act = e.getActionMasked();

        if (act == MotionEvent.ACTION_DOWN) {
            downX = lastX = x;
            downY = lastY = y;
            dragging = false;
            mine = false;
            pressedKey = null;

            if (mode == MODE_SETTINGS) {
                if (backArrow.contains(x, y)) {
                    pressedKey = backArrow;
                    invalidate();
                    return true;
                }
                if (segHold.contains(x, y) || segTap.contains(x, y)) {
                    setHold(segHold.contains(x, y));
                    tick();
                    return true;
                }
                if (togHaptic.contains(x, y)) {
                    haptic = !haptic;
                    notify("haptic", haptic);
                    tick();
                    invalidate();
                    return true;
                }
                if (togLock.contains(x, y)) {
                    lockKeys = !lockKeys;
                    notify("lock", lockKeys);
                    tick();
                    invalidate();
                    return true;
                }
                if (togEdge.contains(x, y)) {
                    edgeScroll = !edgeScroll;
                    notify("edge", edgeScroll);
                    tick();
                    invalidate();
                    return true;
                }
                if (btnFind.contains(x, y)) {
                    pressedKey = btnFind;
                    invalidate();
                    return true;
                }
                if (btnManual.contains(x, y)) {
                    pressedKey = btnManual;
                    invalidate();
                    return true;
                }
                return true;
            }

            if (gearR.contains(x, y)) {
                mode = MODE_SETTINGS;
                tick();
                invalidate();
                return true;
            }
            if (micR.contains(x, y)) {
                pressedKey = micR;
                invalidate();
                // 按住模式：按下就开始录，抬手才停（之前漏了这一步，录音根本不会启动）
                if (holdMode && !talking) {
                    if (handler != null) handler.onTalkStart();
                }
                return true;
            }
            if ((backR.contains(x, y) || enterR.contains(x, y)) && !(talking && lockKeys)) {
                pressedKey = backR.contains(x, y) ? backR : enterR;
                invalidate();
                return true;
            }
            if (padR.contains(x, y)) {
                inPad = true;
                inEdge = edgeScroll && x > padR.right - 60 * dp;
                return true;
            }
            return true;
        }

        if (act == MotionEvent.ACTION_MOVE) {
            float dx = x - lastX, dy = y - lastY;
            lastX = x;
            lastY = y;
            if (Math.abs(x - downX) > 6 * dp || Math.abs(y - downY) > 6 * dp) {
                dragging = true;
            }
            if (mode == MODE_MAIN && inPad && dragging && !talking) {
                if (inEdge) {
                    int step = (int) (-dy / (6 * dp));
                    if (step != 0) doCtrl(Link.OP_SCROLL, step, 0);
                } else {
                    doCtrl(Link.OP_MOVE, (int) (dx * 1.5f), (int) (dy * 1.5f));
                }
            }
            return true;
        }

        if (act == MotionEvent.ACTION_UP || act == MotionEvent.ACTION_CANCEL) {
            if (mode == MODE_SETTINGS) {
                if (pressedKey == backArrow) {
                    mode = MODE_MAIN;
                    tick();
                    invalidate();
                } else if (pressedKey == btnFind) {
                    pressedKey = null;
                    invalidate();
                    if (handler != null) handler.onRediscover();
                } else if (pressedKey == btnManual) {
                    pressedKey = null;
                    invalidate();
                    if (handler != null) handler.onManualIp();
                } else {
                    pressedKey = null;
                    invalidate();
                }
                return true;
            }

            // 兜底：某些输入法/辅助功能注入的事件里没有 ACTION_DOWN，
            // 此时 pressedKey 是空的，直接按抬手坐标判断命中了谁
            RectF hit = pressedKey;
            if (hit == null) {
                if (micR.contains(x, y)) hit = micR;
                else if (backR.contains(x, y)) hit = backR;
                else if (enterR.contains(x, y)) hit = enterR;
            }

            if (hit == micR) {
                pressedKey = null;
                invalidate();
                if (holdMode) {
                    if (handler != null) handler.onTalkStop();
                } else {
                    if (talking) {
                        if (handler != null) handler.onTalkStop();
                    } else {
                        if (handler != null) handler.onTalkStart();
                    }
                }
                tick();
                return true;
            }

            if (hit == backR || hit == enterR) {
                int op = hit == backR ? Link.OP_BACK : Link.OP_ENTER;
                pressedKey = null;
                invalidate();
                if (!(talking && lockKeys)) {
                    doCtrl(op, 0, 0);
                    tick();
                }
                return true;
            }

            if (inPad) {
                inPad = false;
                if (!dragging && !talking && searching) {
                    if (handler != null) handler.onRediscover();
                } else if (!dragging && !talking && padR.contains(x, y)) {
                    // 双击 = 左键
                    long now = SystemClock.elapsedRealtime();
                    if (now - lastTapAt < 300
                            && Math.abs(x - tapX) < 40 * dp && Math.abs(y - tapY) < 40 * dp) {
                        doCtrl(Link.OP_LEFT, 0, 0);
                        tick();
                        lastTapAt = 0;
                    } else {
                        lastTapAt = now;
                        tapX = x;
                        tapY = y;
                    }
                }
                return true;
            }
            return true;
        }
        return true;
    }

    private void setHold(boolean on) {
        holdMode = on;
        notify("hold", on);
        invalidate();
    }

    private void notify(String key, boolean v) {
        if (handler != null) handler.onPrefChanged(key, v);
    }

    private void doCtrl(int op, int dx, int dy) {
        if (handler != null) handler.onCtrl(op, dx, dy);
    }

    private void tick() {
        if (!haptic) return;
        try {
            performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP,
                    HapticFeedbackConstants.FLAG_IGNORE_GLOBAL_SETTING);
        } catch (Exception ignored) {
        }
    }

    // ---------------------------------------------------------------- 文本辅助

    private void text(Canvas c, float x, float y, String s, float size, int color, boolean bold) {
        tp.setColor(color);
        tp.setTextSize(size * dp);
        tp.setTypeface(Typeface.create("sans-serif", bold ? Typeface.BOLD : Typeface.NORMAL));
        c.drawText(s, x, y, tp);
    }

    private void textC(Canvas c, float cx, float baseline, String s, float size, int color, boolean bold) {
        tp.setColor(color);
        tp.setTextSize(size * dp);
        tp.setTypeface(Typeface.create("sans-serif", bold ? Typeface.BOLD : Typeface.NORMAL));
        c.drawText(s, cx - tp.measureText(s) / 2, baseline, tp);
    }

    private void label(Canvas c, float x, float y, String s) {
        tp.setColor(C_MUTED);
        tp.setTextSize(12 * dp);
        tp.setTypeface(Typeface.create("sans-serif", Typeface.NORMAL));
        c.drawText(s, x, y, tp);
    }
}
