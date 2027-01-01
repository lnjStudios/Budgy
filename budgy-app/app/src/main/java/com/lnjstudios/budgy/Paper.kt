package com.lnjstudios.budgy

import android.annotation.SuppressLint
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.view.MotionEvent
import android.view.View
import kotlin.math.hypot

/** The line around the bill while the camera looks at it. */
class Outline(screen: Screen) : View(screen) {
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = screen.dp(3).toFloat(); strokeJoin = Paint.Join.ROUND; color = screen.getColor(R.color.brand) }
    private val fill = Paint().apply { color = screen.getColor(R.color.press) }
    private var points: FloatArray? = null
    /** In this view's own pixels. */
    fun show(quad: FloatArray?) { points = quad; invalidate() }
    override fun onDraw(canvas: Canvas) { points?.let { p -> shape(p).let { canvas.drawPath(it, fill); canvas.drawPath(it, line) } } }
}

private fun shape(p: FloatArray) = Path().apply { moveTo(p[0], p[1]); for (i in 1..3) lineTo(p[i * 2], p[i * 2 + 1]); close() }

/** The photo before it is saved: cut out and laid flat by its corners, or whole with the corners to drag (`adjusting`). */
class Paper(private val screen: Screen, private val photo: Bitmap, quad: FloatArray?) : View(screen) {
    /** Where the bill is (Crop's corners), null for the whole photo. */
    var quad = quad; private set
    private var flat = quad?.let { Crop.flat(photo, it) }
    private val smooth = Paint(Paint.FILTER_BITMAP_FLAG)
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = screen.dp(3).toFloat(); color = screen.getColor(R.color.brand) }
    private val dot = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = screen.getColor(R.color.brand) }
    private val core = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = -1 }
    private val shade = Paint().apply { color = 0x99000000.toInt() }
    private val at = RectF()
    private var held = -1

    var adjusting = false
        set(on) {
            field = on
            if (on) { if (this.quad == null) this.quad = floatArrayOf(.08f, .08f, .92f, .08f, .92f, .92f, .08f, .92f) }
            else flat = this.quad?.let { Crop.flat(photo, it) }
            invalidate()
        }

    /** No cutting at all. */
    fun whole() { quad = null; flat = null; adjusting = false }

    override fun onDraw(canvas: Canvas) {
        val b = if (adjusting) photo else flat ?: photo
        val room = if (adjusting) screen.dp(18) else screen.dp(8)
        val scale = minOf((width - 2f * room) / b.width, (height - 2f * room) / b.height)
        at.set(0f, 0f, b.width * scale, b.height * scale); at.offset((width - at.width()) / 2, (height - at.height()) / 2)
        canvas.drawBitmap(b, null, at, smooth)
        if (!adjusting) return
        val p = quad!!.points()
        canvas.drawPath(Path().apply { fillType = Path.FillType.EVEN_ODD; addRect(at, Path.Direction.CW); addPath(shape(p)) }, shade)
        canvas.drawPath(shape(p), line)
        for (i in 0..3) { canvas.drawCircle(p[i * 2], p[i * 2 + 1], screen.dp(12).toFloat(), dot); canvas.drawCircle(p[i * 2], p[i * 2 + 1], screen.dp(5).toFloat(), core) }
    }

    private fun FloatArray.points() = FloatArray(8) { if (it % 2 == 0) at.left + this[it] * at.width() else at.top + this[it] * at.height() }

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(e: MotionEvent): Boolean {
        if (!adjusting) return false
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                val p = quad!!.points()
                held = (0..3).minByOrNull { hypot(p[it * 2] - e.x, p[it * 2 + 1] - e.y) }!!.takeIf { hypot(p[it * 2] - e.x, p[it * 2 + 1] - e.y) < screen.dp(56) } ?: -1
                if (held >= 0) parent.requestDisallowInterceptTouchEvent(true)
            }
            MotionEvent.ACTION_MOVE -> if (held >= 0) {
                quad = quad!!.copyOf().also { it[held * 2] = ((e.x - at.left) / at.width()).coerceIn(0f, 1f); it[held * 2 + 1] = ((e.y - at.top) / at.height()).coerceIn(0f, 1f) }
                invalidate()
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> held = -1
        }
        return held >= 0
    }
}
