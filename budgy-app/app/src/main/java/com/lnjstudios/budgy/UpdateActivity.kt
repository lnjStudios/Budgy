package com.lnjstudios.budgy

import android.os.Bundle
import android.view.Gravity
import android.widget.LinearLayout
import java.io.IOException
import kotlin.concurrent.thread

/** Which Budgy this is, whether there is a newer one, and taking it. */
class UpdateActivity : Screen() {
    private val bird by lazy { Bird(this) }
    private val title by lazy { text("", 26f, weight = 600).apply { gravity = Gravity.CENTER; setPadding(0, dp(36), 0, 0) } }
    private val about by lazy { text("", 16f, R.color.dim).apply { gravity = Gravity.CENTER; setPadding(dp(12), dp(8), dp(12), 0) } }
    private lateinit var news: LinearLayout
    private lateinit var foot: LinearLayout
    private var busy = false

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        foot = column().apply { setPadding(dp(20), 0, dp(20), dp(20)) }
        news = column()
        page(foot).apply { addView(head("Updates")); addView(bird, LinearLayout.LayoutParams(dp(168), dp(168)).apply { gravity = Gravity.CENTER; topMargin = dp(56) }); addView(title); addView(about); addView(news) }
        if (Update.on) look() else draw()
    }

    override fun onResume() { super.onResume(); Update.told = { runOnUiThread { if (!isDestroyed) { busy = false; draw() } } } }
    override fun onPause() { Update.told = null; super.onPause() }

    private fun say(what: String, more: String) { title.text = what; about.text = more; news.removeAllViews(); foot.removeAllViews() }

    /** Only after a check, so it never calls an old answer the latest. */
    private fun draw() {
        if (busy) return
        val new = Update.ready(this)
        val problem = Update.problem(this)
        val mine = "Installed version: ${BuildConfig.VERSION_NAME}"
        bird.rest()
        if (new == null) {
            if (!Update.on) say("Budgy ${BuildConfig.VERSION_NAME}", "Updates are off in this build")
            else if (problem != null) { val checked = Update.lookedAt(this); say("Couldn't check for updates", "$problem\n\n$mine" + if (checked == 0L) "" else "\nLast checked ${ago(checked)}") }
            else say("You're on the latest version", mine)
            if (Update.on) foot.addView(button(if (problem != null) "Try again" else "Check again", main = false) { look() })
            return
        }
        say("Version ${new.name} is available", (Update.wrong(this) ?: problem)?.let { "$it\n\n$mine" } ?: mine)
        if (new.news.isNotEmpty()) { news.addView(heading("What's new")); news.addView(card(text(new.news, 17f).apply { setPadding(dp(20), dp(18), dp(20), dp(18)) }, top = 8)) }
        foot.addView(button(if (Update.wrong(this) != null) "Try again" else "Update") { take(new) })
    }

    private fun look() {
        if (busy) return
        busy = true
        say("Checking for updates…", "")
        bird.busy()
        val from = System.currentTimeMillis()
        thread {
            val wrong = try { Update.look(applicationContext); null } catch (e: IOException) { e.message }
            Thread.sleep(maxOf(0, from + 900 - System.currentTimeMillis()))     // not a flicker
            runOnUiThread { if (!isDestroyed) { busy = false; draw(); if (wrong == null && Update.ready(this) == null) bird.done() } }
        }
    }

    private fun take(new: Update) {
        if (busy) return
        busy = true
        say("Downloading…", "")
        bird.busy(0f)
        val app = applicationContext
        thread {
            try {
                // Asked for afresh first: it may have been replaced since.
                val newest = try { Update.look(app) } catch (e: IOException) { null } ?: new
                newest.install(app) { part -> runOnUiThread { if (busy) { bird.busy(part); about.text = "${(part * 100).toInt()}%"; if (part >= 1f) { title.text = "Installing…"; about.text = "Budgy will close. Open it again in a moment."; bird.busy() } } } }
            } catch (e: IOException) { Update.failed(app, e.message!!) }
        }
    }
}
