package com.yan.watchmic;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.os.SystemClock;
import android.view.View;

/**
 * 屏幕右缘那条细光带：转盘在转的时候亮一下，告诉用户「电脑收到了」。
 *
 * 为什么要这个：转表冠是无声的，转完根本不知道电脑那头动了没有 ——
 * 手指挡着半个屏幕，也看不见页面滚没滚。这条带子随方向亮、刻度跟着滚，
 * 扫一眼就知道有没有在工作。松手 0.6 秒后自己淡出，不挡视线。
 *
 * 宽度只有 6dp，是从手表布局里硬挤出来的（圆盘 148dp 居中，左右各剩 20dp）。
 */
public class CrownBar extends View {

    private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint stroke = new Paint(Paint.ANTI_ALIAS_FLAG);

    private float offset = 0f;      // 刻度滚动累计
    private int dir = 0;            // +1 往上滚，-1 往下滚
    private long lastT = 0L;

    public CrownBar(Context c) {
        super(c);
        stroke.setStyle(Paint.Style.STROKE);
        stroke.setStrokeCap(Paint.Cap.ROUND);
        setLayerType(LAYER_TYPE_HARDWARE, null);
    }

    private float dp(float v) {
        return v * getResources().getDisplayMetrics().density;
    }

    /** 滚了 step 格。按 Android 约定：step 正 = 往下翻页。 */
    public void tick(int step) {
        if (step == 0) {
            return;
        }
        dir = step > 0 ? -1 : 1;          // 往下翻亮下面的箭头
        offset -= step * dp(3.4f);        // 往下翻时内容往上走，刻度跟着往上滑
        lastT = SystemClock.uptimeMillis();
        invalidate();
    }

    @Override
    protected void onDraw(Canvas c) {
        long now = SystemClock.uptimeMillis();
        long idle = lastT == 0L ? 99999L : now - lastT;
        float a = idle <= 550L ? 1f : Math.max(0f, 1f - (idle - 550L) / 420f);
        if (a <= 0f) {
            return;
        }

        float w = getWidth(), h = getHeight();
        float bw = dp(6);
        float left = (w - bw) / 2f;
        RectF track = new RectF(left, dp(2), left + bw, h - dp(2));

        // 轨道
        fill.setColor(0xFF16202A);
        c.drawRoundRect(track, bw / 2f, bw / 2f, fill);
        stroke.setStrokeWidth(dp(0.5f));
        stroke.setColor(0xFF2A3A46);
        c.drawRoundRect(track, bw / 2f, bw / 2f, stroke);

        // 刻度：跟着 offset 滚，超出轨道就裁掉
        c.save();
        c.clipRect(track);
        float gap = dp(7.5f);
        float ox = ((offset % gap) + gap) % gap;
        stroke.setStrokeWidth(dp(1.2f));
        for (float y = track.top + ox; y < track.bottom; y += gap) {
            // 越靠中间越亮，两端淡出，看起来像条转动的轴
            float mid = Math.abs(y - track.centerY()) / (track.height() / 2f);
            int alpha = (int) (200 * (1f - mid * 0.85f) * a);
            stroke.setColor((Math.max(0, alpha) << 24) | 0x004FE39C);
            c.drawLine(track.left + dp(1.4f), y, track.right - dp(1.4f), y, stroke);
        }
        c.restore();

        // 方向箭头：往哪滚亮哪边
        stroke.setStrokeWidth(dp(1.3f));
        int col = ((int) (230 * a) << 24) | 0x009BF2DA;
        stroke.setColor(col);
        float cx = track.centerX();
        float topY = track.top + dp(6), botY = track.bottom - dp(6);
        float s = dp(2.6f);
        if (dir >= 0) {
            c.drawLine(cx - s, topY + s, cx, topY, stroke);
            c.drawLine(cx + s, topY + s, cx, topY, stroke);
        }
        if (dir <= 0) {
            c.drawLine(cx - s, botY - s, cx, botY, stroke);
            c.drawLine(cx + s, botY - s, cx, botY, stroke);
        }

        // 还在淡出中，保持刷新
        if (a < 1f) {
            postInvalidateOnAnimation();
        }
    }
}
