package com.lnjstudios.budgy

import android.animation.ValueAnimator
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PathMeasure
import android.graphics.drawable.AnimatedVectorDrawable
import android.view.View
import android.view.animation.DecelerateInterpolator
import android.view.animation.LinearInterpolator
import android.view.animation.OvershootInterpolator
import android.widget.FrameLayout
import android.widget.ImageView

/** Budgy's logo on a round of the page, a ring around it. `busy`: the bird hops and the ring goes round, or fills to how much is
 *  done. `done`: a tick is drawn over it. The update page and the sync page are built on it. */
class Bird(private val screen: Screen) : FrameLayout(screen) {
    private val size = screen.dp(168)
    private val hop = screen.getDrawable(R.drawable.bird) as AnimatedVectorDrawable
    private val face = ImageView(screen).apply { setImageDrawable(hop); scaleType = ImageView.ScaleType.CENTER_CROP; background = screen.round(R.color.brand, 60); clipToOutline = true }
    private val ring = Ring()

    init {
        clipChildren = false
        background = screen.raised(84, 7f)
        val small = screen.dp(120)
        addView(face, LayoutParams(small, small, android.view.Gravity.CENTER))
        addView(ring, LayoutParams(size, size))
        contentDescription = "Budgy"
    }

    override fun onMeasure(w: Int, h: Int) = super.onMeasure(MeasureSpec.makeMeasureSpec(size, MeasureSpec.EXACTLY), MeasureSpec.makeMeasureSpec(size, MeasureSpec.EXACTLY))

    /** `part`: how much is done, 0 to 1, where that is known. */
    fun busy(part: Float? = null) { if (!hop.isRunning) hop.start(); ring.turn(part) }
    fun rest() { hop.reset(); ring.clear() }
    fun done() {
        hop.reset(); ring.tick()
        face.scaleX = 0.9f; face.scaleY = 0.9f
        face.animate().scaleX(1f).scaleY(1f).setDuration(450).setInterpolator(OvershootInterpolator(3f)).start()
    }
    override fun onDetachedFromWindow() { hop.stop(); ring.clear(); super.onDetachedFromWindow() }

    private inner class Ring : View(screen) {
        private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = screen.dp(6).toFloat(); strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND; color = screen.getColor(R.color.accent) }
        private val cover = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = screen.getColor(R.color.accent) }
        private val white = Paint(line).apply { strokeWidth = screen.dp(9).toFloat(); color = screen.getColor(R.color.on_accent) }
        private var moving: ValueAnimator? = null
        private var from = -90f
        private var sweep = 0f
        private var ticked = 0f

        fun clear() { moving?.cancel(); moving = null; sweep = 0f; ticked = 0f; invalidate() }

        fun turn(part: Float?) {
            ticked = 0f
            if (part != null) { moving?.cancel(); moving = null; from = -90f; sweep = 360 * part.coerceIn(0f, 1f); invalidate(); return }
            if (moving != null) return
            sweep = 90f
            moving = ValueAnimator.ofFloat(-90f, 270f).apply { duration = 1100; repeatCount = ValueAnimator.INFINITE; interpolator = LinearInterpolator(); addUpdateListener { from = it.animatedValue as Float; invalidate() }; start() }
        }

        fun tick() {
            moving?.cancel(); from = -90f; sweep = 360f
            moving = ValueAnimator.ofFloat(0f, 1f).apply { duration = 520; interpolator = DecelerateInterpolator(); addUpdateListener { ticked = it.animatedValue as Float; invalidate() }; start() }
        }

        override fun onDraw(canvas: Canvas) {
            val in_ = screen.dp(10).toFloat()
            if (sweep > 0) canvas.drawArc(in_, in_, width - in_, height - in_, from, sweep, false, line)
            if (ticked == 0f) return
            val c = width / 2f
            canvas.drawCircle(c, c, screen.dp(60) * minOf(1f, ticked * 2), cover)
            val u = screen.dp(60) / 12f
            val whole = PathMeasure(Path().apply { moveTo(c - 5 * u, c + 0.4f * u); lineTo(c - 1.4f * u, c + 4 * u); lineTo(c + 5.2f * u, c - 3.8f * u) }, false)
            val shown = Path().also { whole.getSegment(0f, whole.length * ((ticked - 0.35f) / 0.65f).coerceIn(0f, 1f), it, true) }
            if (ticked > 0.35f) canvas.drawPath(shown, white)
        }
    }
}
