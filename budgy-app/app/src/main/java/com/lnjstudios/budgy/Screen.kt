package com.lnjstudios.budgy

import android.annotation.SuppressLint
import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.Canvas
import android.graphics.ColorFilter
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PixelFormat
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.os.Build
import android.os.Bundle
import android.os.VibrationEffect
import android.os.Vibrator
import android.provider.MediaStore
import android.text.InputType
import android.text.format.DateUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowInsets
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import java.util.Calendar
import java.util.Locale

/** What every screen shares: the picked theme and the soft-UI pieces they are drawn with (the web app's look). */
abstract class Screen : Activity() {
    protected val settings by lazy { Settings(this) }
    private var theme = ""
    val dark get() = resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK == Configuration.UI_MODE_NIGHT_YES

    override fun attachBaseContext(base: Context) {
        super.attachBaseContext(base)
        theme = Settings(base).theme
        if (theme != "system") applyOverrideConfiguration(Configuration().apply { uiMode = if (theme == "dark") Configuration.UI_MODE_NIGHT_YES else Configuration.UI_MODE_NIGHT_NO })
    }

    override fun onStart() { super.onStart(); shown++; Bell.open(this) }
    override fun onStop() { shown--; super.onStop() }

    override fun onResume() { super.onResume(); front = this; if (theme != settings.theme) recreate() }
    override fun onPause() { if (front === this) front = null; super.onPause() }

    companion object {
        /** How many of Budgy's screens are in sight. */
        @Volatile var shown = 0; private set
        /** The one being used. */
        @Volatile var front: Screen? = null; private set
    }

    /** A screen's name, and the way out of it. */
    protected fun head(name: String) = LinearLayout(this).apply {
        gravity = Gravity.CENTER_VERTICAL; clipChildren = false
        addView(icon(R.drawable.ic_back, "Back") { finish() }, LinearLayout.LayoutParams(dp(48), dp(48)).apply { marginEnd = dp(16) })
        addView(text(name, 28f, weight = 600), LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
    }

    /** The camera's picture is 4:3, upright here: no stretching. */
    protected fun eyeHeight() = minOf((resources.displayMetrics.widthPixels - dp(40)) * 4 / 3, resources.displayMetrics.heightPixels * 11 / 20)

    protected fun buzz() = getSystemService(Vibrator::class.java).vibrate(VibrationEffect.createOneShot(60, VibrationEffect.DEFAULT_AMPLITUDE))

    /** Android's own picker, which hands over only the one picked (onActivityResult, code 1). False when there is none. */
    @Suppress("DEPRECATION")
    protected fun pickPicture() = try {
        startActivityForResult(if (Build.VERSION.SDK_INT >= 33) Intent(MediaStore.ACTION_PICK_IMAGES).setType("image/*") else Intent(Intent.ACTION_GET_CONTENT).setType("image/*").addCategory(Intent.CATEGORY_OPENABLE), 1)
        true
    } catch (e: ActivityNotFoundException) { false }

    fun amountBox(known: String) = box("₹", known, InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL).apply { contentDescription = "Amount in rupees"; textSize = 24f }

    /** A note was kept: what asked for it is answered. */
    protected fun saved(notice: Int) {
        if (notice != 0) Notices.done(this, notice)
        Toast.makeText(this, "Saved", Toast.LENGTH_SHORT).show()
        setResult(RESULT_OK); finish()
    }

    /** A scrolling column, with room around it for the cards' shadows. `foot` stays below it. */
    protected fun page(foot: View? = null): LinearLayout {
        val list = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(20), dp(12), dp(20), dp(28)); clipChildren = false; clipToPadding = false }
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(ScrollView(context).apply { isVerticalScrollBarEnabled = false; addView(list) }, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
            foot?.let { addView(it) }
        }
        setContentView(root)
        keepOffBars(root)
        return list
    }

    fun text(words: String, size: Float, color: Int = R.color.text, weight: Int = 400) = TextView(this).apply {
        text = words; textSize = size; setTextColor(getColor(color)); typeface = resources.getFont(R.font.outfit); fontVariationSettings = "'wght' $weight"
    }

    fun heading(words: String) = text(words, 15f, R.color.dim, 600).apply { setPadding(dp(4), dp(28), 0, dp(4)); if (Build.VERSION.SDK_INT >= 28) isAccessibilityHeading = true }

    /** One line of a list: what it is, more about it, and at the end what it is worth or what a tap does. */
    fun row(name: String, about: String, end: String = "", endColor: Int = R.color.accent_text, side: View? = null, tap: (() -> Unit)? = null) = LinearLayout(this).apply {
        gravity = Gravity.CENTER_VERTICAL
        setPadding(dp(18), dp(12), dp(18), dp(12)); minimumHeight = dp(60)
        addView(column(text(name, 17f, weight = 500), text(about, 14f, R.color.dim).takeIf { about.isNotEmpty() }), LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        if (end.isNotEmpty()) addView(text(end, 15f, endColor, 600).apply { setPadding(dp(12), 0, 0, 0) })
        side?.let(::addView)
        if (tap != null) press(20, tap)
    }

    /** A row's icon, saying what a tap does: open, download. */
    fun sign(image: Int, says: String? = null, color: Int = R.color.dim) = ImageView(this).apply {
        setImageResource(image); imageTintList = ColorStateList.valueOf(getColor(color)); contentDescription = says
        layoutParams = LinearLayout.LayoutParams(dp(24), dp(24)).apply { marginStart = dp(12) }
    }

    /** Allowed (green tick) or not (red cross). */
    fun badge(good: Boolean) = sign(if (good) R.drawable.ic_check else R.drawable.ic_close, if (good) "Allowed" else "Not allowed", R.color.background).apply {
        background = round(if (good) R.color.accent else R.color.spend, 13); setPadding(dp(5), dp(5), dp(5), dp(5)); layoutParams.width = dp(26); layoutParams.height = dp(26)
    }

    fun column(vararg views: View?) = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; clipChildren = false; clipToPadding = false; views.filterNotNull().forEach(::addView) }

    /** A raised card holding these, one under the other. */
    fun card(vararg views: View?, top: Int = 14) = column(*views).apply { background = Soft(this@Screen, 22); layoutParams = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(top) } }

    fun button(words: String, main: Boolean = true, tap: () -> Unit) = text(words, 18f, if (main) R.color.on_accent else R.color.accent_text, 600).apply {
        gravity = Gravity.CENTER; background = raised(28, face = if (main) R.color.accent else R.color.background)
        layoutParams = LinearLayout.LayoutParams(MATCH_PARENT, dp(56)).apply { topMargin = dp(16) }
        press(28, tap)
    }

    fun icon(image: Int, says: String, tap: () -> Unit) = ImageView(this).apply {
        setImageResource(image); imageTintList = ColorStateList.valueOf(getColor(R.color.dim)); contentDescription = says
        scaleType = ImageView.ScaleType.CENTER; background = Soft(this@Screen, 16)
        layoutParams = LinearLayout.LayoutParams(dp(48), dp(48)).apply { marginStart = dp(14) }
        press(16, tap)
    }

    /** Some of these, one picked. */
    fun choice(options: List<Pair<String, String>>, picked: String, pick: (String) -> Unit) = LinearLayout(this).apply {
        background = sunk(28); clipChildren = false; clipToPadding = false; setPadding(dp(6), dp(6), dp(6), dp(6))
        layoutParams = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(14) }
        options.forEach { (key, name) ->
            val on = key == picked
            addView(text(name, 16f, if (on) R.color.accent_text else R.color.dim, 500).apply {
                gravity = Gravity.CENTER; isSelected = on; if (on) background = raised(23, 4f); press(23) { pick(key) }
            }, LinearLayout.LayoutParams(0, dp(46), 1f))
        }
    }

    /** How much of it is gone, 0 to 1. */
    fun meter(part: Float, over: Boolean): View = FrameLayout(this).apply {
        background = sunk(7, 2f); layoutParams = LinearLayout.LayoutParams(MATCH_PARENT, dp(14)).apply { topMargin = dp(14) }
        val fill = View(context).apply { background = round(if (over) R.color.spend else R.color.accent, 7) }
        addView(fill, FrameLayout.LayoutParams(0, MATCH_PARENT))
        addOnLayoutChangeListener { v, _, _, _, _, _, _, _, _ ->
            val wide = (v.width * part.coerceIn(0f, 1f)).toInt()
            if (fill.layoutParams.width != wide) fill.post { fill.layoutParams = fill.layoutParams.apply { width = wide } }
        }
    }

    fun View.press(radius: Int, tap: () -> Unit) {
        foreground = RippleDrawable(ColorStateList.valueOf(getColor(R.color.press)), null, GradientDrawable().apply { setColor(-1); cornerRadius = dp(radius).toFloat() })
        isClickable = true; isFocusable = true; setOnClickListener { tap() }
    }

    fun raised(radius: Int, high: Float = 5f, face: Int = R.color.background) = Soft(this, radius, high = high, face = face)
    fun sunk(radius: Int, high: Float = 3f) = Soft(this, radius, sunk = true, high = high)
    fun round(color: Int, radius: Int) = GradientDrawable().apply { setColor(getColor(color)); cornerRadius = dp(radius).toFloat() }
    fun dp(n: Int) = (n * resources.displayMetrics.density).toInt()
}

/** The web app's two surfaces (`--raised`, `--inset` in app.css), light from above left. Lifted off the page: it draws outside its
 *  bounds, so parents must not clip. Pressed into it (`sunk`): the shadow is its own edge's, falling inwards. */
class Soft(context: Context, radius: Int, private val sunk: Boolean = false, high: Float = 5f, face: Int = R.color.background) : Drawable() {
    private val d = context.resources.displayMetrics.density
    private val corner = radius * d
    private val shadows = listOf(high * d to context.getColor(R.color.shadow), -high * d to context.getColor(R.color.shine)).map { (off, color) ->
        Paint(Paint.ANTI_ALIAS_FLAG).apply { this.color = context.getColor(face); setShadowLayer(high * 1.9f * d, off, off, color) }
    }
    private val plain = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = context.getColor(face) }
    private val edge = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = d; color = context.getColor(R.color.well) }
    private val shape = Path()
    private val around = Path()

    override fun onBoundsChange(b: Rect) {
        val r = minOf(corner, b.height() / 2f, b.width() / 2f)
        shape.rewind(); shape.addRoundRect(RectF(b), r, r, Path.Direction.CW)
        around.rewind(); around.fillType = Path.FillType.EVEN_ODD
        around.addRect(RectF(b).apply { inset(-40 * d, -40 * d) }, Path.Direction.CW); around.addPath(shape)
    }

    override fun draw(canvas: Canvas) {
        if (sunk) {
            canvas.drawPath(shape, plain)
            canvas.save(); canvas.clipPath(shape)
            shadows.forEach { canvas.drawPath(around, it) }
            canvas.restore()
        } else shadows.forEach { canvas.drawPath(shape, it) }
        if (Build.VERSION.SDK_INT < 28) canvas.drawPath(shape, edge)   // no shadows on shapes there
    }
    override fun setAlpha(alpha: Int) = Unit
    override fun setColorFilter(filter: ColorFilter?) = Unit
    @Deprecated("Deprecated in Java") override fun getOpacity() = PixelFormat.TRANSLUCENT
}

/** Android 15 and later draw apps behind the status bar and keyboard: pad a screen's root clear of them. */
@SuppressLint("WrongConstant")
fun keepOffBars(root: View) = root.setOnApplyWindowInsetsListener { v, insets ->
    if (Build.VERSION.SDK_INT >= 30) {
        val i = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
        v.setPadding(i.left, i.top, i.right, i.bottom)
        WindowInsets.CONSUMED
    } else insets
}

/** ₹ with Indian grouping: ₹1,23,456. */
fun inr(paise: Long): String {
    val digits = Math.round(Math.abs(paise) / 100.0).toString()
    val head = digits.dropLast(3).reversed().chunked(2).joinToString(",").reversed()
    return (if (paise <= -50) "−₹" else "₹") + (if (head.isEmpty()) digits else "$head,${digits.takeLast(3)}")
}

private val MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")

/** "Today", "Tomorrow", "Yesterday", else "15th Nov". */
fun dayWords(day: String, now: Long = System.currentTimeMillis()): String {
    val near = listOf("Yesterday" to -1, "Today" to 0, "Tomorrow" to 1).firstOrNull { (_, off) ->
        day == Figures.day(Calendar.getInstance().apply { timeInMillis = now; add(Calendar.DATE, off) }.timeInMillis)
    }
    if (near != null) return near.first
    val (_, m, d) = day.split("-").map(String::toInt)
    return "$d${if (d in 11..13) "th" else when (d % 10) { 1 -> "st"; 2 -> "nd"; 3 -> "rd"; else -> "th" }} ${MONTHS[m - 1]}"
}

fun monthName(now: Long): String = Calendar.getInstance().apply { timeInMillis = now }.getDisplayName(Calendar.MONTH, Calendar.LONG, Locale.ENGLISH)!!

fun clock(minutes: Int) = "%d:%02d %s".format((minutes / 60 + 11) % 12 + 1, minutes % 60, if (minutes < 720) "am" else "pm")

fun ago(time: Long) = if (System.currentTimeMillis() - time < DateUtils.MINUTE_IN_MILLIS) "just now"
    else DateUtils.getRelativeTimeSpanString(time, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS).toString()
