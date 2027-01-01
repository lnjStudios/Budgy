package com.lnjstudios.budgy

import android.os.SystemClock
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.inputmethod.InputMethodManager
import java.io.IOException
import kotlin.concurrent.thread

/** The page over everything while Budgy syncs: the bird at work, then a tick, and it fades away by itself. */
class Cover(private val screen: Screen, what: String) {
    private val since = SystemClock.uptimeMillis()
    private val bird = Bird(screen)
    private val title = screen.text(what, 24f, weight = 600).apply { gravity = Gravity.CENTER; setPadding(screen.dp(28), screen.dp(36), screen.dp(28), 0); accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
    private val about = screen.text("", 16f, R.color.dim).apply { gravity = Gravity.CENTER; setPadding(screen.dp(36), screen.dp(8), screen.dp(36), 0) }
    private val page = screen.column(bird, title, about).apply { gravity = Gravity.CENTER; setBackgroundColor(screen.getColor(R.color.background)); isClickable = true; alpha = 0f }

    init {
        val root = screen.window.decorView as ViewGroup
        screen.getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(root.windowToken, 0)
        (bird.layoutParams as android.widget.LinearLayout.LayoutParams).gravity = Gravity.CENTER
        root.addView(page, MATCH_PARENT, MATCH_PARENT)
        page.animate().alpha(1f).setDuration(180).start()
        bird.busy()
    }

    fun done(what: String, more: String) = after(900) { bird.done(); title.text = what; about.text = more; leave(1_900) }
    fun wrong(why: String) = after(500) { bird.rest(); title.text = "Not synced"; about.text = why; page.setOnClickListener { leave(0) }; leave(6_000) }

    /** Long enough on screen to be seen at all. */
    private fun after(least: Long, then: () -> Unit) { page.postDelayed(then, maxOf(0, since + least - SystemClock.uptimeMillis())) }
    private fun leave(wait: Long) { page.postDelayed({ page.animate().alpha(0f).setDuration(350).withEndAction { (page.parent as? ViewGroup)?.removeView(page) }.start() }, wait) }
}

/** Fetches the form, the reminders and the figures, with the page over it. On the main thread; `after` too. */
fun Screen.sync(after: () -> Unit = {}) {
    val cover = Cover(this, "Getting your latest form…")
    val app = applicationContext
    thread {
        val wrong = try { Refresh.now(app, all = true); null } catch (e: IOException) { e }
        Reminders.ring(app)
        runOnUiThread {
            when (wrong) {
                null -> cover.done("Synced", "Form, reminders and figures are up to date")
                is FormPage.Near -> cover.done("Synced", "Form and reminders are up to date. ${FormPage.Near.WHY}")
                else -> cover.wrong(wrong.message!!)
            }
            after()
        }
    }
}
