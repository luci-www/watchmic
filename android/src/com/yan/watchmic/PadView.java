package com.yan.watchmic;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.RectF;
import android.graphics.Shader;
import android.os.SystemClock;
import android.view.MotionEvent;
import android.view.View;
import android.view.animation.DecelerateInterpolator;

/**
 * 腕麦的圆形触控盘。
 *
 * 一颗按钮要同时承担三件事，必须用状态机把它们分开：
 *   PENDING  按下后的 200ms 观察期 —— 既没移动也没抬起，才真正开麦。
 *            双击的每一下都短于 200ms，所以天然不会误触发说话。
 *   DRAG     手指位移超过阈值，立刻取消开麦，转为移动光标。
 *   TALKING  正在收音，此时忽略移动。
 *
 * 视觉：圆盘 + 十字参考线 + 可跟随手指的麦克风按钮，收音时整块变红并出脉冲环。
 */
public class PadView extends View {

    public interface Listener {
        /** 相对位移（已乘灵敏度），单位像素 */
        void onMove(int dx, int dy);

        void onLeftClick();

        void onTalkStart();

        void onTalkEnd();

        /** 是否处于空闲态；外层据此显示/隐藏操作提示 */
        void onIdleChanged(boolean idle);
    }

    private static final int IDLE = 0, PENDING = 1, DRAG = 2, TALKING = 3;

    private static final long TALK_DELAY = 200L;
    private static final long DBL_WINDOW = 400L;

    private static final int C_DOT = 0xFF4FE39C;
    private static final int C_CROSS = 0xFF2E3E52;
    private static final int C_KNOB = 0xFF44576F;
    private static final int C_HINT = 0xFF556376;
    private static final int C_ICON = 0xFF06231B;
    private static final int C_ICON_REC = 0xFF3B0D09;

    private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint stroke = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint label = new Paint(Paint.ANTI_ALIAS_FLAG);

    private float R, BR, DRAG_R, THRESH;
    private float bx, by;                 // 按钮相对圆心的视觉偏移
    private int state = IDLE;
    private float lastX, lastY, moved;
    private long talkT0, flashT;
    private long lastTapT = -100000L;
    private float sens = 1.8f;
    private float accX, accY;

    private Listener listener;
    private ValueAnimator back;

    private final Runnable talkRunnable = new Runnable() {
        @Override
        public void run() {
            if (state == PENDING) {
                state = TALKING;
                talkT0 = SystemClock.uptimeMillis();
                if (listener != null) {
                    listener.onTalkStart();
                    listener.onIdleChanged(false);
                }
                invalidate();
            }
        }
    };

    public PadView(Context c) {
        super(c);
        stroke.setStyle(Paint.Style.STROKE);
        stroke.setStrokeCap(Paint.Cap.ROUND);
        label.setTextAlign(Paint.Align.CENTER);
        setLayerType(LAYER_TYPE_HARDWARE, null);
    }

    public void setListener(Listener l) {
        listener = l;
    }

    public void setSensitivity(float s) {
        sens = Math.max(0.5f, Math.min(4f, s));
    }

    public boolean isTalking() {
        return state == TALKING;
    }

    private float dp(float v) {
        return v * getResources().getDisplayMetrics().density;
    }

    @Override
    protected void onSizeChanged(int w, int h, int ow, int oh) {
        R = Math.min(w, h) / 2f - dp(1);
        BR = dp(26);
        DRAG_R = Math.max(dp(18), R - BR - dp(8));
        THRESH = dp(5);
        label.setTextSize(dp(7.5f));
    }

    // ---------------- 手势 ----------------

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        float cx = getWidth() / 2f, cy = getHeight() / 2f;
        float px = e.getX() - cx, py = e.getY() - cy;

        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                if (Math.hypot(px, py) > R) return false;   // 圆形以外不响应
                if (back != null) back.cancel();
                lastX = e.getX();
                lastY = e.getY();
                moved = 0;
                state = PENDING;
                removeCallbacks(talkRunnable);
                postDelayed(talkRunnable, TALK_DELAY);
                invalidate();
                return true;

            case MotionEvent.ACTION_MOVE: {
                float dx = e.getX() - lastX, dy = e.getY() - lastY;
                lastX = e.getX();
                lastY = e.getY();
                moved += Math.hypot(dx, dy);

                if (state == PENDING && moved > THRESH) {
                    removeCallbacks(talkRunnable);
                    state = DRAG;
                    if (listener != null) listener.onIdleChanged(false);
                }
                if (state == DRAG) {
                    float nx = bx + dx, ny = by + dy;
                    float d = (float) Math.hypot(nx, ny);
                    if (d > DRAG_R) {
                        nx = nx / d * DRAG_R;
                        ny = ny / d * DRAG_R;
                    }
                    bx = nx;
                    by = ny;
                    // 小数部分留在累加器里，避免慢速微调时每帧都被截成 0
                    accX += dx * sens;
                    accY += dy * sens;
                    int sx = (int) accX, sy = (int) accY;
                    if (sx != 0 || sy != 0) {
                        accX -= sx;
                        accY -= sy;
                        if (listener != null) listener.onMove(sx, sy);
                    }
                    invalidate();
                }
                return true;
            }

            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_CANCEL:
                removeCallbacks(talkRunnable);
                if (state == TALKING) {
                    if (listener != null) listener.onTalkEnd();
                } else if (state == DRAG) {
                    animateBack();
                } else if (state == PENDING) {
                    handleTap();
                }
                state = IDLE;
                if (listener != null) listener.onIdleChanged(true);
                invalidate();
                return true;
        }
        return super.onTouchEvent(e);
    }

    private void handleTap() {
        long now = SystemClock.uptimeMillis();
        if (now - lastTapT < DBL_WINDOW) {
            lastTapT = -100000L;
            flashT = now;
            if (listener != null) listener.onLeftClick();
        } else {
            lastTapT = now;
        }
    }

    private void animateBack() {
        if (bx == 0 && by == 0) return;
        final float fx = bx, fy = by;
        if (back != null) back.cancel();
        back = ValueAnimator.ofFloat(1f, 0f);
        back.setDuration(240);
        back.setInterpolator(new DecelerateInterpolator());
        back.addUpdateListener(new ValueAnimator.AnimatorUpdateListener() {
            @Override
            public void onAnimationUpdate(ValueAnimator a) {
                float f = (Float) a.getAnimatedValue();
                bx = fx * f;
                by = fy * f;
                invalidate();
            }
        });
        back.start();
    }

    // ---------------- 绘制 ----------------

    @Override
    protected void onDraw(Canvas c) {
        final float now = SystemClock.uptimeMillis();
        c.save();
        c.translate(getWidth() / 2f, getHeight() / 2f);

        drawDisc(c);
        drawCross(c);
        if (state == TALKING) drawPulse(c, now);
        drawMicButton(c);
        if (flashT > 0) drawFlash(c, now);

        c.restore();

        // 动效未结束时保持刷新
        if (state == TALKING || flashT > 0) postInvalidateOnAnimation();
    }

    private void drawDisc(Canvas c) {
        RadialGradient g = new RadialGradient(0, -R * 0.2f, R * 1.25f,
                new int[]{0xFF18222D, 0xFF10161E, 0xFF0A0F15},
                new float[]{0f, 0.6f, 1f}, Shader.TileMode.CLAMP);
        fill.setStyle(Paint.Style.FILL);
        fill.setShader(g);
        c.drawCircle(0, 0, R, fill);
        fill.setShader(null);

        stroke.setStrokeWidth(dp(0.5f));
        stroke.setColor(0xFF243040);
        c.drawCircle(0, 0, R - dp(0.3f), stroke);
    }

    private void drawCross(Canvas c) {
        float arm = R * 0.86f;
        stroke.setStrokeWidth(dp(0.5f));
        stroke.setColor(C_CROSS);
        c.drawLine(0, -arm, 0, arm, stroke);
        c.drawLine(-arm, 0, arm, 0, stroke);

        fill.setColor(C_KNOB);
        float d = dp(1.3f), e = R * 0.9f;
        c.drawCircle(0, -e, d, fill);
        c.drawCircle(0, e, d, fill);
        c.drawCircle(-e, 0, d, fill);
        c.drawCircle(e, 0, d, fill);

        // 拖动时在圆心留一个回位锚点
        if (state == DRAG) {
            stroke.setStrokeWidth(dp(0.5f));
            stroke.setColor(0x337FE3C0);
            c.drawCircle(0, 0, BR, stroke);
        }
    }

    private void drawPulse(Canvas c, float now) {
        stroke.setStyle(Paint.Style.STROKE);
        stroke.setStrokeWidth(dp(0.9f));
        float elapsed = now - talkT0;
        for (int i = 0; i < 3; i++) {
            float ph = ((elapsed % 1700f) / 1700f + i / 3f) % 1f;
            float rr = BR * (1f + ph * 1.15f);
            stroke.setColor((Math.max(0, (int) (120 * (1f - ph))) << 24) | 0x00FF8276);
            c.drawCircle(bx, by, rr, stroke);
        }
    }

    private void drawMicButton(Canvas c) {
        // 光晕：用径向渐变代替 shadowLayer，硬件层下也稳定
        int glow = state == TALKING ? 0xFFED5F52 : 0xFF5FCBAC;
        RadialGradient halo = new RadialGradient(bx, by + dp(3), BR * 1.4f,
                new int[]{((state == TALKING ? 0x58 : 0x30) << 24) | (glow & 0xFFFFFF),
                        0x00000000},
                new float[]{0.62f, 1f}, Shader.TileMode.CLAMP);
        fill.setShader(halo);
        c.drawCircle(bx, by + dp(3), BR * 1.4f, fill);
        fill.setShader(null);

        int[] cols;
        if (state == TALKING) {
            cols = new int[]{0xFFFF9C90, 0xFFED5F52, 0xFFCE3F36};
        } else if (state == PENDING || state == DRAG) {
            cols = new int[]{0xFFB6F7E4, 0xFF77D9BC, 0xFF4CB194};
        } else {
            cols = new int[]{0xFF9BF2DA, 0xFF5FCBAC, 0xFF3CA184};
        }
        LinearGradient lg = new LinearGradient(bx - BR, by - BR, bx + BR, by + BR,
                cols, null, Shader.TileMode.CLAMP);
        fill.setShader(lg);
        c.drawCircle(bx, by, BR, fill);
        fill.setShader(null);

        // 极轻的高光，避免按钮看起来像个套了一圈的饼
        fill.setColor(0x12FFFFFF);
        c.drawCircle(bx - BR * 0.26f, by - BR * 0.4f, BR * 0.5f, fill);

        int iconColor = state == TALKING ? C_ICON_REC : C_ICON;
        float h = BR * 1.0f;
        if (state == TALKING) {
            drawStop(c, bx, by, h * 0.62f, iconColor);
        } else {
            drawMic(c, bx, by, h, iconColor);
        }
    }

    /** 麦克风：胶囊 + 下方托架 + 竖杆 */
    private void drawMic(Canvas c, float cx, float cy, float h, int color) {
        fill.setStyle(Paint.Style.FILL);
        fill.setColor(color);

        float capW = h * 0.33f, capH = h * 0.545f;
        float top = cy - h * 0.5f;
        RectF cap = new RectF(cx - capW / 2, top, cx + capW / 2, top + capH);
        c.drawRoundRect(cap, capW / 2, capW / 2, fill);

        stroke.setStyle(Paint.Style.STROKE);
        stroke.setStrokeWidth(h * 0.072f);
        stroke.setStrokeCap(Paint.Cap.ROUND);
        stroke.setColor(color);
        float arcR = h * 0.24f, arcCy = cy - h * 0.065f;
        c.drawArc(new RectF(cx - arcR, arcCy - arcR, cx + arcR, arcCy + arcR), 0, 180, false, stroke);
        c.drawLine(cx, arcCy + arcR, cx, cy + h * 0.35f, stroke);
    }

    private void drawStop(Canvas c, float cx, float cy, float s, int color) {
        fill.setStyle(Paint.Style.FILL);
        fill.setColor(color);
        RectF r = new RectF(cx - s / 2, cy - s / 2, cx + s / 2, cy + s / 2);
        c.drawRoundRect(r, s * 0.26f, s * 0.26f, fill);
    }

    private void drawFlash(Canvas c, float now) {
        float el = now - flashT;
        if (el > 480) {
            flashT = 0;
            return;
        }
        float ph = el / 480f;
        stroke.setStyle(Paint.Style.STROKE);
        stroke.setStrokeWidth(dp(1.4f));
        stroke.setColor((Math.max(0, (int) (200 * (1 - ph))) << 24) | 0x007FE3C0);
        c.drawCircle(bx, by, BR * (1f + ph * 0.9f), stroke);
    }

    @Override
    protected void onDetachedFromWindow() {
        removeCallbacks(talkRunnable);
        if (back != null) back.cancel();
        super.onDetachedFromWindow();
    }
}
