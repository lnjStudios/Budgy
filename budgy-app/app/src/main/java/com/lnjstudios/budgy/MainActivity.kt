package com.lnjstudios.budgy

import android.content.Intent
import android.os.Bundle
import android.text.format.DateUtils
import java.io.IOException
import kotlin.concurrent.thread

/** What opening Budgy shows: the form, empty and ready for the next spend. Saved, it empties itself again. */
class MainActivity : FormActivity() {
    private var shown: Pair<Long, String>? = null     // which form, and on which day: it knows weekends
    private var asking = false

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        if (state == null && !settings.welcomed) startActivity(Intent(this, SetupActivity::class.java))
    }

    override fun noForm() {
        page().apply {
            addView(text("Budgy", 28f, weight = 600))
            addView(card(text("Not connected yet", 22f, weight = 600), text("The form for your spends comes from Budgy on the laptop.", 17f, R.color.dim).apply { setPadding(0, dp(8), 0, 0) }, top = 28).apply { setPadding(dp(24), dp(24), dp(24), dp(24)) })
            addView(button("Connect") { startActivity(Intent(context, SetupActivity::class.java)) })
            addView(button("Settings", main = false) { startActivity(Intent(context, SettingsActivity::class.java)) })
        }
    }

    override fun done() = fill("")

    override fun fill(alert: String) { shown = now(); super.fill(alert) }
    private fun now() = FormPage(this).fetchedAt to Figures.day(System.currentTimeMillis())

    override fun onResume() {
        super.onResume()
        if (web == null && FormPage(this).ready) show()
        Refresh.done = { runOnUiThread { if (!isDestroyed) fresh() } }
        Sender.start(this)
        Refresh.plan(this)
        Reminders.ring(this)
        PaymentListener.wake(this)
        fresh()
        if (Update.on && System.currentTimeMillis() - Update.lookedAt(this) > 5 * DateUtils.HOUR_IN_MILLIS) thread {
            try { Update.look(applicationContext); runOnUiThread { if (!isDestroyed) fresh() } } catch (e: IOException) { /* next time */ }
        }
        if (!asking && FormPage(this).ready && System.currentTimeMillis() - (Figures.last(this)?.at ?: 0) > DateUtils.MINUTE_IN_MILLIS) {
            asking = true
            val app = applicationContext
            thread { try { Refresh.now(app) } catch (e: IOException) { /* the last figures stay; the Today screen says why */ }; Reminders.ring(app); asking = false }
        }
    }

    override fun onPause() { Refresh.done = null; super.onPause() }

    /** The latest figures; a newer form too, unless something is being filled in. */
    private fun fresh() {
        val page = web ?: return
        page.evaluateJavascript("window.budgyFigures && budgyFigures()", null)
        if (shown != now()) page.evaluateJavascript("!window.budgyEmpty || budgyEmpty()") { if (it == "true" && !isDestroyed) fill("") }
    }
}
