package com.lnjstudios.budgy

import android.os.SystemClock
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.inputmethod.InputMethodManager
import java.lang.ref.WeakReference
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
        // In place of the last one, which may still be saying that it failed: under this, it would come back into sight.
        last?.get()?.takeIf { it.page.isAttachedToWindow }?.let { page.alpha = 1f; it.gone() } ?: page.animate().alpha(1f).setDuration(180).start()
        last = WeakReference(this)
        bird.busy()
    }

    fun done(what: String, more: String) = after(900) { bird.done(); title.text = what; about.text = more; leave(1_900) }
    fun wrong(why: String) = after(500) { bird.rest(); title.text = "Not synced"; about.text = why; page.setOnClickListener { leave(0) }; leave(6_000) }

    /** Long enough on screen to be seen at all. */
    private fun after(least: Long, then: () -> Unit) { page.postDelayed(then, maxOf(0, since + least - SystemClock.uptimeMillis())) }
    private fun leave(wait: Long) { page.postDelayed({ page.animate().alpha(0f).setDuration(350).withEndAction(::gone).start() }, wait) }
    private fun gone() { (page.parent as? ViewGroup)?.removeView(page) }

    companion object {
        private var last: WeakReference<Cover>? = null
        /** One is at work right now: a second sync joins it instead of covering it. */
        @Volatile var up = false
    }
}

/** Fetches the form, the reminders and the figures, with the page over it. On the main thread; `after` too. */
fun Screen.sync(after: () -> Unit = {}) {
    val cover = if (Cover.up) null else Cover(this, "Getting your latest form…")
    if (cover != null) Cover.up = true
    val app = applicationContext
    thread {
        val wrong = OneSync.of.run { Refresh.all(app) }
        Reminders.ring(app)
        runOnUiThread {
            if (cover != null) Cover.up = false
            when (wrong) {
                null -> cover?.done("Synced", "Form, reminders and figures are up to date")
                is FormPage.Mostly -> cover?.done("Synced", wrong.message!!)
                else -> cover?.wrong(wrong.message!!)
            }
            after()
        }
    }
}
