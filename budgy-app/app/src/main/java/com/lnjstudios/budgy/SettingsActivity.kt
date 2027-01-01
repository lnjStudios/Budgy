package com.lnjstudios.budgy

import android.app.UiModeManager
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.text.format.DateUtils
import android.view.Gravity
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.ImageView
import android.widget.LinearLayout
import kotlin.concurrent.thread

class SettingsActivity : Screen() {
    private lateinit var list: LinearLayout
    private var open = false      // the permissions, folded at first
    private val steps by lazy { Steps(this, ::draw) }

    override fun onCreate(state: Bundle?) { super.onCreate(state); list = page() }
    override fun onResume() { super.onResume(); draw() }
    override fun onDestroy() { Ears.rest(); super.onDestroy() }
    override fun onRequestPermissionsResult(code: Int, permissions: Array<String>, results: IntArray) { steps.answered(permissions, results); draw() }

    private fun draw() {
        list.removeAllViews()
        list.addView(head("Settings"))

        val form = FormPage(this)
        if (!form.ready) list.addView(card(row("Not connected", "Scan the QR code from Budgy on the server", "Connect", tap = steps::askLink), top = 24))
        val permissions = steps.permissions()
        val off = permissions.filterNot { it.done }
        if (off.isNotEmpty()) {
            list.addView(text("Needs permission", 15f, R.color.spend_text, 600).apply { setPadding(dp(4), dp(24), 0, dp(4)) })
            list.addView(card(*off.map { row(it.name, it.why, "Allow") { allow(it) } }.toTypedArray(),
                row("“Restricted setting” message?", "In App info, tap ⋮ > Allow restricted settings, then try again", side = sign(R.drawable.ic_right), tap = steps::appInfo).takeIf { off.any { it.ask == null && !it.extra } }, top = 8))
        }

        list.addView(heading("Theme"))
        list.addView(choice(listOf("system" to "System", "light" to "Light", "dark" to "Dark"), settings.theme) { settings.theme = it; look(it); recreate() })

        if (form.ready) top("Server", "Last synced ${ago(maxOf(form.toldAt, Figures.last(this)?.at ?: 0))}", icon(R.drawable.ic_qr, "Connect again with a QR code or link", steps::askLink), icon(R.drawable.ic_sync, "Sync now") { sync { if (!isDestroyed) draw() } })

        top("Reminders", "", icon(R.drawable.ic_add, "Add reminder") { edit(null) })
        val own = settings.reminders.sortedBy { it.at }
        list.addView(card(*own.map { r -> row(r.text, "${clock(r.at)}, ${days(r.days)}", side = switch(r.on, r.text) { change { settings.reminders = settings.reminders.map { if (it.id == r.id) it.copy(on = !it.on) else it } } }) { edit(r) } }.toTypedArray(),
            row("Bills and paydays", if (settings.budgyOn) "${clock(settings.budgyAt)}, on days something is due" else "Off", side = switch(settings.budgyOn, "Bills and paydays") { change { settings.budgyOn = !settings.budgyOn } }, tap = ::budgyTime), top = 8))

        list.addView(heading("Payments"))
        val apps = settings.paymentApps
        list.addView(card(
            row("Payment apps", if (apps.isEmpty()) "None selected" else apps.mapNotNull(settings::name).sorted().joinToString(), side = sign(R.drawable.ic_right), tap = ::pickApps),
            row("Activity log", "When you used a payment app", side = sign(R.drawable.ic_right), tap = ::noticed), top = 8))

        list.addView(heading("Voice notes"))
        list.addView(card(row("Speech to text", if (!Ears.there(this)) "Not available on this phone" else Ears.LANGUAGES.first { it.first == settings.speech }.second, side = sign(R.drawable.ic_right), tap = { speech(::draw) }), top = 8))

        list.addView(heading("Permissions"))
        list.addView(card(row(if (off.isEmpty()) "All allowed" else "${off.size} not allowed", "", side = sign(R.drawable.ic_down, if (open) "Hide" else "Show all").apply { rotation = if (open) 180f else 0f }) { open = !open; draw() },
            *(if (open) permissions.map { row(it.name, if (it.done) "" else it.why, side = badge(it.done)) { allow(it) } } else emptyList()).toTypedArray(), top = 8))

        list.addView(heading("App version"))
        val new = Update.ready(this)
        list.addView(card(row("Budgy ${BuildConfig.VERSION_NAME}", if (Update.on) Update.line(new?.name, Update.problem(this), Update.lookedAt(this).takeIf { it > 0 }?.let { ago(it) }) else "Updates are off in this build",
            side = if (new != null) sign(R.drawable.ic_download, "Update", R.color.accent_text) else sign(R.drawable.ic_right)) { startActivity(Intent(this, UpdateActivity::class.java)) }, top = 8))
    }

    /** A heading with what can be done there at its right. */
    private fun top(name: String, about: String, vararg icons: ImageView) = list.addView(LinearLayout(this).apply {
        gravity = Gravity.CENTER_VERTICAL; clipChildren = false
        addView(column(heading(name).apply { setPadding(dp(4), 0, 0, 0) }, text(about, 14f, R.color.dim).apply { setPadding(dp(4), dp(2), 0, 0) }.takeIf { about.isNotEmpty() }), LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        icons.forEach(::addView)
    }, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(26); bottomMargin = dp(4) })

    private fun allow(step: Step) { if (step.say == null || step.done) step.open() else ask(step) }

    /** Tells Android too, so the first moment of the app opening is in the right colours. */
    private fun look(theme: String) {
        if (Build.VERSION.SDK_INT >= 31) getSystemService(UiModeManager::class.java).setApplicationNightMode(
            when (theme) { "light" -> UiModeManager.MODE_NIGHT_NO; "dark" -> UiModeManager.MODE_NIGHT_YES; else -> UiModeManager.MODE_NIGHT_AUTO })
    }

    // ---------- reminders ----------

    /** Rings what was due under the old list first, then sets the alarm for the new one. */
    private fun change(what: () -> Unit) { Reminders.ring(this); what(); Reminders.ring(this); draw() }

    private fun edit(old: Reminder?) {
        var at = old?.at ?: (10 * 60)
        val picked = (old?.days ?: Settings.WEEKDAYS).toMutableSet()
        val sheet = Sheet(this, if (old == null) "Add reminder" else "Edit reminder")
        val words = box("Commute today?", old?.text.orEmpty(), InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES)
        val save = button("Save") {
            val said = words.text.toString().trim()
            if (said.isEmpty()) sheet.wrong("Enter a name")
            else if (picked.isEmpty()) sheet.wrong("Select at least one day")
            else {
                val new = old?.copy(text = said, at = at, days = picked, on = true) ?: Reminder(text = said, at = at, days = picked)
                change { settings.reminders = settings.reminders.filter { it.id != new.id } + new }
                sheet.dismiss()
            }
        }
        val other = if (old == null) button("Cancel", main = false) { sheet.dismiss() }
            else button("Delete", main = false) { change { settings.reminders = settings.reminders.filter { it.id != old.id } }; sheet.dismiss() }
        sheet.fill(words, timeBox(at) { at = it }, text("Days", 14f, R.color.dim, 500).apply { setPadding(dp(4), dp(10), 0, 0) },
            chips(WEEK.map { it.take(1) to it }, 7, { day(it) in picked }) { if (!picked.remove(day(it))) picked += day(it) }).foot(pair(other, save)).show()
    }

    private fun budgyTime() {
        var at = settings.budgyAt
        val sheet = Sheet(this, "Bills and paydays", "Time of the daily reminder, when something is due")
        sheet.fill(timeBox(at) { at = it }).foot(pair(button("Cancel", main = false) { sheet.dismiss() }, button("Save") { change { settings.budgyAt = at; settings.budgyOn = true }; sheet.dismiss() })).show()
    }

    /** Monday first (0) to Calendar's Sunday first (1). */
    private fun day(i: Int) = (i + 1) % 7 + 1
    private fun days(days: Set<Int>) = when (days) {
        Settings.WEEKDAYS -> "weekdays"
        (1..7).toSet() -> "every day"
        else -> (0..6).filter { day(it) in days }.joinToString(" ") { WEEK[it].take(3) }
    }

    /** A step only the person can say is done. */
    private fun ask(step: Step) {
        val sheet = Sheet(this, step.name, step.why)
        sheet.fill(button("Open settings") { sheet.dismiss(); step.open() }, button("Done", main = false) { sheet.dismiss(); step.say?.invoke() }).show()
    }

    // ---------- payments ----------

    private fun pickApps() {
        val picked = settings.paymentApps.toMutableSet()
        val sheet = Sheet(this, "Payment apps")
        val list = column(text("Loading…", 16f, R.color.dim).apply { setPadding(dp(4), dp(12), 0, dp(12)) })
        sheet.fill(list).foot(pair(button("Cancel", main = false) { sheet.dismiss() }, button("Save") { settings.paymentApps = picked; draw(); sheet.dismiss() })).show()
        thread {
            val all = settings.installed().sortedByDescending { it.first in picked }
            val pictures = all.associate { (app, _) -> app to ImageView(this) }
            runOnUiThread { list.removeAllViews(); all.forEach { (app, name) -> list.addView(tick(name, app in picked, pictures[app]) { if (it) picked += app else picked -= app }) } }
            // The names at once, each picture as it is read.
            for ((app, view) in pictures) { if (!sheet.isShowing) break; settings.picture(app)?.let { runOnUiThread { view.setImageDrawable(it) } } }
        }
    }

    private fun noticed() {
        val sheet = Sheet(this, "Activity log")
        val lines = VisitLog.lines(this).map { (at, words) -> row(words, DateUtils.formatDateTime(this, at, DateUtils.FORMAT_SHOW_DATE or DateUtils.FORMAT_SHOW_TIME or DateUtils.FORMAT_ABBREV_ALL)).apply { setPadding(dp(4), dp(8), dp(4), dp(8)); minimumHeight = 0 } }
        sheet.fill(*lines.toTypedArray().ifEmpty { arrayOf(row("No activity yet", "Needs the payment notifications and usage access permissions")) }).foot(button("Close", main = false) { sheet.dismiss() }).show()
    }

    private companion object { val WEEK = listOf("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday") }
}
