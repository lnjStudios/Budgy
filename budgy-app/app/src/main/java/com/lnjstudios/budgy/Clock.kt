package com.lnjstudios.budgy

import android.annotation.SuppressLint
import android.graphics.Canvas
import android.graphics.Paint
import android.os.Bundle
import android.view.Gravity
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.LinearLayout
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin

/** A clock face with one hand: tap or drag it round. Twelve hours, or sixty minutes with every fifth written. */
@SuppressLint("ViewConstructor")
private class Dial(private val screen: Screen, var minutes: Boolean, var value: Int, private val turned: (Int) -> Unit, private val let: () -> Unit) : View(screen) {
    private val hand = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = screen.getColor(R.color.accent); strokeWidth = screen.dp(2).toFloat() }
    private val words = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        textSize = android.util.TypedValue.applyDimension(android.util.TypedValue.COMPLEX_UNIT_SP, 17f, resources.displayMetrics); textAlign = Paint.Align.CENTER; typeface = resources.getFont(R.font.outfit); fontVariationSettings = "'wght' 500"
    }

    init { background = screen.sunk(500, 4f); isFocusable = true }

    override fun onMeasure(w: Int, h: Int) { val side = min(MeasureSpec.getSize(w), screen.dp(264)); setMeasuredDimension(side, side) }

    override fun onDraw(canvas: Canvas) {
        val mid = width / 2f
        val reach = mid - screen.dp(30)
        fun x(turn: Double) = mid + (reach * sin(turn * 2 * Math.PI)).toFloat()
        fun y(turn: Double) = mid - (reach * cos(turn * 2 * Math.PI)).toFloat()
        val at = value / if (minutes) 60.0 else 12.0
        canvas.drawLine(mid, mid, x(at), y(at), hand)
        canvas.drawCircle(mid, mid, screen.dp(4).toFloat(), hand)
        canvas.drawCircle(x(at), y(at), screen.dp(21).toFloat(), hand)
        val drop = (words.descent() + words.ascent()) / 2
        for (i in 0 until 12) {
            val n = if (minutes) i * 5 else i
            if (minutes && n != value && min((n - value + 60) % 60, (value - n + 60) % 60) <= 2) continue   // half under the hand's end
            words.color = screen.getColor(if (n == value) R.color.on_accent else R.color.text)
            canvas.drawText(if (minutes) "%02d".format(n) else "${if (i == 0) 12 else i}", x(i / 12.0), y(i / 12.0) - drop, words)
        }
        // Between two written minutes: a dot, so it shows where the hand is.
        if (minutes && value % 5 != 0) canvas.drawCircle(x(at), y(at), screen.dp(3).toFloat(), Paint(Paint.ANTI_ALIAS_FLAG).apply { color = screen.getColor(R.color.on_accent) })
    }

    override fun onTouchEvent(e: MotionEvent): Boolean {
        when (e.action) {
            MotionEvent.ACTION_DOWN, MotionEvent.ACTION_MOVE -> {
                parent.requestDisallowInterceptTouchEvent(true)   // the sheet must not scroll under the hand
                val dx = e.x - width / 2f; val dy = e.y - height / 2f
                if (dx * dx + dy * dy < screen.dp(24) * screen.dp(24)) return true
                val round = (atan2(dx, -dy) / (2 * Math.PI) + 1) % 1
                // A tap lands on the written minutes, dragging gives any.
                turn(if (!minutes) (round * 12).roundToInt() % 12 else if (e.action == MotionEvent.ACTION_DOWN) (round * 12).roundToInt() % 12 * 5 else if (moved(e)) (round * 60).roundToInt() % 60 else value)
                if (e.action == MotionEvent.ACTION_DOWN) { downX = e.x; downY = e.y; far = false }
            }
            MotionEvent.ACTION_UP -> { performClick(); let() }
        }
        return true
    }

    private var downX = 0f
    private var downY = 0f
    private var far = false
    private fun moved(e: MotionEvent): Boolean { if (Math.hypot((e.x - downX).toDouble(), (e.y - downY).toDouble()) > screen.dp(12)) far = true; return far }

    private fun turn(to: Int) {
        if (to == value) return
        value = to; performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK); turned(to); invalidate()
    }

    override fun performClick(): Boolean { super.performClick(); return true }

    // For a screen reader: one step up or down.
    override fun onInitializeAccessibilityNodeInfo(info: AccessibilityNodeInfo) {
        super.onInitializeAccessibilityNodeInfo(info)
        info.className = "android.widget.SeekBar"
        info.contentDescription = if (minutes) "Minutes, $value" else "Hour, ${if (value == 0) 12 else value}"
        info.addAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_SCROLL_FORWARD); info.addAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_SCROLL_BACKWARD)
    }
    override fun performAccessibilityAction(action: Int, args: Bundle?): Boolean {
        val step = when (action) { AccessibilityNodeInfo.ACTION_SCROLL_FORWARD -> 1; AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD -> -1; else -> return super.performAccessibilityAction(action, args) }
        val all = if (minutes) 60 else 12
        turn((value + step + all) % all)
        return true
    }
}

/** A time to pick on a clock face: the hour, then by itself the minutes; a tap on either above goes back to it. */
fun Screen.timeBox(start: Int, changed: (Int) -> Unit): LinearLayout {
    var at = start
    val parts = List(2) { text("", 40f, weight = 600).apply { gravity = Gravity.CENTER } }
    val halves = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; clipChildren = false }
    lateinit var dial: Dial
    fun paint() {
        parts[0].text = "${(at / 60 + 11) % 12 + 1}"; parts[1].text = "%02d".format(at % 60)
        parts.forEachIndexed { i, part ->
            val on = dial.minutes == (i == 1)
            part.background = if (on) sunk(18) else raised(18, 3f); part.setTextColor(getColor(if (on) R.color.accent_text else R.color.dim)); part.isSelected = on
            part.contentDescription = if (i == 0) "Hour ${part.text}" else "Minutes ${part.text}"
        }
        halves.removeAllViews()
        listOf("am", "pm").forEachIndexed { i, name ->
            val on = at / 720 == i
            halves.addView(text(name, 16f, if (on) R.color.accent_text else R.color.dim, 600).apply {
                gravity = Gravity.CENTER; isSelected = on; background = if (on) sunk(14) else raised(14, 3f)
                press(14) { at = i * 720 + at % 720; changed(at); paint() }
            }, LinearLayout.LayoutParams(dp(58), dp(34)).apply { if (i > 0) topMargin = dp(8) })
        }
    }
    fun show(minutes: Boolean) { dial.minutes = minutes; dial.value = if (minutes) at % 60 else at / 60 % 12; dial.invalidate(); paint() }
    dial = Dial(this, false, at / 60 % 12, { to -> at = if (dial.minutes) at / 60 * 60 + to else at / 720 * 720 + to * 60 + at % 60; changed(at); paint() }, { if (!dial.minutes) dial.postDelayed({ show(true) }, 180) })
    parts.forEachIndexed { i, part -> part.press(18) { show(i == 1) } }
    paint()
    return column(
        LinearLayout(this).apply {
            gravity = Gravity.CENTER; clipChildren = false; clipToPadding = false; setPadding(0, dp(18), 0, 0)
            addView(parts[0], LinearLayout.LayoutParams(dp(88), dp(76)))
            addView(text(":", 36f, R.color.dim, 600).apply { gravity = Gravity.CENTER }, LinearLayout.LayoutParams(dp(24), WRAP_CONTENT))
            addView(parts[1], LinearLayout.LayoutParams(dp(88), dp(76)))
            addView(halves, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { marginStart = dp(16) })
        },
        dial.apply { layoutParams = LinearLayout.LayoutParams(dp(264), dp(264)).apply { topMargin = dp(20); bottomMargin = dp(4); gravity = Gravity.CENTER_HORIZONTAL } },
    )
}
