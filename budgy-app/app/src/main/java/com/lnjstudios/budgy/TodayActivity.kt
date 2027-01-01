package com.lnjstudios.budgy

import android.content.Intent
import android.os.Bundle
import android.text.format.DateUtils
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.LinearLayout
import android.widget.TextView
import java.io.IOException
import kotlin.concurrent.thread

/** Behind the form's figures: what is left for today, the month, what still needs an answer, and the latest entries. Redrawn whenever it is shown. */
class TodayActivity : Screen() {
    private lateinit var list: LinearLayout
    private var asking = false
    private var trouble: String? = null
    private var status: TextView? = null

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        // The top stays as it is: only what is under it is redrawn, so no tap is lost when figures arrive.
        list = column().apply { clipChildren = false }
        page().apply { addView(head("Today")); addView(list) }
    }

    override fun onResume() {
        super.onResume()
        Sender.sent = { runOnUiThread { if (!isDestroyed) draw() } }
        Sender.start(this)
        draw()
        if (System.currentTimeMillis() - (Figures.last(this)?.at ?: 0) > DateUtils.MINUTE_IN_MILLIS) refresh()
    }

    override fun onPause() { Sender.sent = null; super.onPause() }

    private fun refresh() {
        if (asking || !FormPage(this).ready) return
        asking = true
        val app = applicationContext
        thread {
            val said = try { Refresh.now(app); null } catch (e: IOException) { e.message }
            Reminders.ring(app)
            runOnUiThread { asking = false; trouble = said; if (!isDestroyed) draw() }
        }
        status?.text = "Asking the server…"
    }

    private fun draw() {
        val now = System.currentTimeMillis()
        val last = Figures.last(this)
        val made = Store.of(this).since(now - 31 * DateUtils.DAY_IN_MILLIS)
        val n = Figures.now(last, made, now, FormPage(this).limit(last))
        list.removeAllViews()
        list.addView(today(n, last))
        val total = tile(monthName(now), inr(n.everyday + n.fixed), if (n.fixed > 0) "${inr(n.fixed)} of it fixed costs" else "spent so far")
        val left = n.monthLeft?.let { tile(if (it < 0) "Over this month" else "Left this month", inr(Math.abs(it)), if (n.daysLeft == 1) "last day" else "${n.daysLeft} days to go", if (it < 0) R.color.spend_text else R.color.text) }
        list.addView(LinearLayout(this).apply {
            clipChildren = false
            addView(total, LinearLayout.LayoutParams(0, MATCH_PARENT, 1f))
            left?.let { addView(it, LinearLayout.LayoutParams(0, MATCH_PARENT, 1f).apply { marginStart = dp(16) }) }
        }, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(18) })
        list.addView(text(when {
            !FormPage(this).ready -> "Not connected to Budgy yet: open Settings"
            last == null -> trouble ?: "Nothing from the server yet"
            else -> "From the server ${ago(last.at)}" + (trouble?.let { ". $it" } ?: "")
        }, 14f, R.color.dim).apply { setPadding(dp(4), dp(16), dp(4), dp(4)); press(12, ::refresh); status = this })

        val missing = Steps(this, ::draw).all().filterNot { it.done || it.extra }
        if (settings.welcomed && missing.isNotEmpty())
            list.addView(card(row("Setup is not finished", missing.joinToString { it.name }, "Fix") { startActivity(Intent(this, SetupActivity::class.java)) }))

        Update.ready(this)?.let { new -> list.addView(card(row("Budgy ${new.name} is here", new.news, "Update") { startActivity(Intent(this, UpdateActivity::class.java)) })) }

        section("What were these?", Notices.waiting(this).map { row(it.title, it.text, "Log it") { startActivity(FormActivity.intent(this, it.alert, it.id)) } })

        val day = Figures.day(now)
        section("Reminders", FormPage(this).reminders(last).filter { it.from <= day }.map { row(it.title, (if (it.day < day) "Since " else "") + dayWords(it.day), it.amount?.let(::inr).orEmpty(), R.color.text) })

        // Older than this, the laptop no longer says what became of them.
        val mine = Figures.uncounted(last, made.filter { it.madeAt > now - 28 * DateUtils.DAY_IN_MILLIS })
        section(if (last == null) "Logged here" else "Not in Budgy's books yet", mine.take(20).map { e ->
            val state = if (e.sentAt == null) "On phone" else if (last?.notes?.get(Figures.hash(e.body)) == "waiting") "To approve" else "Sent"
            row(e.detail, ago(e.madeAt) + (e.error?.let { " · $it" } ?: ""), state, if (e.sentAt == null) R.color.accent_text else R.color.dim,
                tap = if (e.sentAt == null) ({ Sender.start(this) }) else null)
        })
        section("Latest", last?.entries.orEmpty().take(15).map {
            row(it.name.ifEmpty { it.kind }, listOf(dayWords(it.day), it.category, it.account).filter { w -> w.isNotEmpty() && w != it.name }.joinToString(" · "), (if (it.kind in IN) "+" else "") + inr(it.amount), if (it.kind in IN) R.color.accent_text else R.color.text)
        })
        if (mine.isEmpty() && last?.entries.isNullOrEmpty()) list.addView(text("Nothing logged yet.", 16f, R.color.dim).apply { setPadding(dp(4), dp(28), 0, 0) })
    }

    private fun section(name: String, rows: List<LinearLayout>) {
        if (rows.isEmpty()) return
        list.addView(heading(name))
        list.addView(card(*rows.toTypedArray(), top = 8))
    }

    private fun today(n: Figures.Now, last: Figures?) = card(top = 20).apply {
        setPadding(dp(24), dp(20), dp(24), dp(24))
        val left = n.dayLeft
        val over = left != null && left < 0
        addView(text(if (left == null) "Spent today" else if (over) "Over for today" else "Left for today", 16f, R.color.dim, 500))
        addView(text(inr(if (left == null) n.spentToday else Math.abs(left)), 48f, if (over) R.color.spend_text else R.color.text, 600))
        addView(text(when {
            left != null -> if (n.dayFree > 0) "${inr(n.spentToday)} spent of ${inr(n.dayFree)}" else "This month's money is used up"
            last == null -> "What is left for today shows after the first sync with the server"
            else -> "Set your income in Budgy's Plan to see what is left for today"
        }, 16f, R.color.dim))
        if (left != null) addView(meter(if (n.dayFree > 0) n.spentToday.toFloat() / n.dayFree else 1f, over))
    }

    private fun tile(name: String, amount: String, about: String, color: Int = R.color.text) = card(text(name, 15f, R.color.dim, 500), text(amount, 24f, color, 600), text(about, 14f, R.color.dim)).apply { setPadding(dp(18), dp(16), dp(14), dp(16)) }

    private companion object { val IN = setOf("income", "repaid", "borrowed", "from_wealth") }
}
