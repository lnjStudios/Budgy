package com.lnjstudios.budgy

import android.app.Dialog
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView

/** Budgy's own pop-up, like the web app's sheets: a card over the dimmed screen, closed by a tap beside it. Never Android's
 *  dialogs, lists or pickers. `fill` puts things in the part that scrolls; `foot` stays under it. */
class Sheet(private val screen: Screen, title: String, about: String = "") : Dialog(screen, R.style.Theme_Budgy_Sheet) {
    private val list = screen.column().apply { clipChildren = false; clipToPadding = false; setPadding(screen.dp(22), screen.dp(4), screen.dp(22), screen.dp(18)) }
    private val foot = screen.column().apply { clipChildren = false; setPadding(screen.dp(22), 0, screen.dp(22), screen.dp(22)) }
    private val wrong = screen.text("", 15f, R.color.spend_text, 500).apply { visibility = View.GONE; setPadding(screen.dp(4), screen.dp(12), 0, 0) }

    init {
        val head = screen.column(screen.text(title, 22f, weight = 600), screen.text(about, 15f, R.color.dim).takeIf { about.isNotEmpty() }).apply { setPadding(screen.dp(24), screen.dp(22), screen.dp(24), screen.dp(8)) }
        val card = screen.column(head).apply {
            background = screen.round(R.color.background, 28); isClickable = true; clipChildren = true   // the list stays out from behind the buttons
            // As tall as what is in it, up to the room there is; then the middle scrolls.
            addView(ScrollView(context).apply { isVerticalScrollBarEnabled = false; addView(list) }, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT, 1f))
            addView(foot)
        }
        val root = FrameLayout(screen).apply {
            setOnClickListener { cancel() }
            addView(card, FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT, Gravity.BOTTOM).apply { setMargins(screen.dp(12), screen.dp(40), screen.dp(12), screen.dp(12)) })
        }
        setContentView(root)
        window!!.setLayout(MATCH_PARENT, MATCH_PARENT)
        keepOffBars(root)
    }

    fun fill(vararg views: View) = apply { views.forEach(list::addView) }
    fun foot(vararg views: View) = apply { foot.addView(wrong); views.forEach(foot::addView) }
    /** Says what is missing, above the buttons. */
    fun wrong(words: String) { wrong.text = words; wrong.visibility = View.VISIBLE }
}

/** Two buttons side by side. */
fun Screen.pair(a: View, b: View) = LinearLayout(this).apply {
    clipChildren = false
    addView(a, LinearLayout.LayoutParams(0, dp(56), 1f).apply { topMargin = dp(16) })
    addView(b, LinearLayout.LayoutParams(0, dp(56), 1f).apply { topMargin = dp(16); marginStart = dp(14) })
}

/** A box to type in. */
fun Screen.box(hint: String, words: String, type: Int) = EditText(this).apply {
    this.hint = hint; setText(words); inputType = type; textSize = 17f; typeface = resources.getFont(R.font.outfit); fontVariationSettings = "'wght' 400"
    setTextColor(getColor(R.color.text)); setHintTextColor(getColor(R.color.dim)); background = sunk(16)
    setPadding(dp(16), dp(14), dp(16), dp(14)); setSelection(text.length)
    layoutParams = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(10) }
}

/** "or", between two ways to do the same thing. */
fun Screen.or() = LinearLayout(this).apply {
    fun line() = View(context).apply { background = round(R.color.well, 1) }
    gravity = Gravity.CENTER_VERTICAL; layoutParams = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(20) }
    addView(line(), LinearLayout.LayoutParams(0, dp(2), 1f))
    addView(text("or", 15f, R.color.dim, 500).apply { setPadding(dp(14), 0, dp(14), 0) })
    addView(line(), LinearLayout.LayoutParams(0, dp(2), 1f))
}

/** Buttons in rows of `across`, pressed in while `on`. Each: what is written on it, and what it is called. */
fun Screen.chips(names: List<Pair<String, String>>, across: Int, on: (Int) -> Boolean, tap: (Int) -> Unit): LinearLayout {
    val all = names.map { text(it.first, 16f, weight = 600).apply { gravity = Gravity.CENTER } }
    fun paint() = all.forEachIndexed { i, chip ->
        chip.background = if (on(i)) sunk(14) else raised(14, 3f); chip.setTextColor(getColor(if (on(i)) R.color.accent_text else R.color.dim))
        chip.isSelected = on(i); chip.contentDescription = names[i].second
    }
    all.forEachIndexed { i, chip -> chip.press(14) { tap(i); paint() } }
    paint()
    return column(*all.chunked(across).map { line ->
        LinearLayout(this).apply {
            clipChildren = false
            layoutParams = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(12) }
            line.forEachIndexed { i, chip -> addView(chip, LinearLayout.LayoutParams(0, dp(42), 1f).apply { if (i > 0) marginStart = dp(11) }) }
        }
    }.toTypedArray())
}

/** On or off. */
fun Screen.switch(on: Boolean, name: String, tap: () -> Unit) = FrameLayout(this).apply {
    background = if (on) round(R.color.accent, 16) else sunk(16); contentDescription = "$name, ${if (on) "on" else "off"}"
    addView(View(context).apply { background = if (on) round(R.color.on_accent, 12) else raised(12, 2f) }, FrameLayout.LayoutParams(dp(22), dp(22), Gravity.CENTER_VERTICAL or if (on) Gravity.END else Gravity.START).apply { setMargins(dp(5), 0, dp(5), 0) })
    layoutParams = LinearLayout.LayoutParams(dp(54), dp(32)).apply { marginStart = dp(12) }
    press(16, tap)
}

/** A line to tick, with a picture before its name if there is one. */
fun Screen.tick(name: String, start: Boolean, picture: ImageView? = null, changed: (Boolean) -> Unit) = LinearLayout(this).apply {
    var on = start
    val mark = ImageView(context).apply { setImageResource(R.drawable.ic_check); setColorFilter(getColor(R.color.on_accent)); scaleType = ImageView.ScaleType.CENTER }
    fun paint() { mark.background = if (on) round(R.color.accent, 9) else sunk(9, 3.5f); mark.imageAlpha = if (on) 255 else 0; contentDescription = "$name, ${if (on) "picked" else "not picked"}" }
    paint()
    gravity = Gravity.CENTER_VERTICAL; minimumHeight = dp(if (picture == null) 52 else 58); setPadding(dp(4), 0, dp(4), 0)
    picture?.let { addView(it, LinearLayout.LayoutParams(dp(38), dp(38)).apply { marginEnd = dp(14) }) }
    addView(text(name, 17f), LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
    addView(mark, LinearLayout.LayoutParams(dp(28), dp(28)))
    press(14) { on = !on; paint(); changed(on) }
}
