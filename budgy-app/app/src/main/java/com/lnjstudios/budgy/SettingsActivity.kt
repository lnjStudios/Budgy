package com.lnjstudios.budgy

import android.app.UiModeManager
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.text.format.DateUtils
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.Toast
import java.io.IOException
import kotlin.concurrent.thread

class SettingsActivity : Screen() {
    private lateinit var list: LinearLayout
    private var open = false      // the setup list, once all of it is on
    private val steps by lazy { Steps(this, ::draw) }

    override fun onCreate(state: Bundle?) { super.onCreate(state); list = page() }
    override fun onResume() { super.onResume(); draw() }
    override fun onDestroy() { Ears.rest(); super.onDestroy() }
    override fun onRequestPermissionsResult(code: Int, permissions: Array<String>, results: IntArray) { steps.answered(permissions, results); draw() }

    private fun draw() {
        list.removeAllViews()
        list.addView(head("Settings"))

        val form = FormPage(this)
        // Connected, the form has its own place below.
        val (on, off) = steps.all().filterNot { form.ready && it.name == Steps.FORM }.partition { it.done }
        val restricted = { row("“Restricted setting”?", "In App info, open the ⋮ menu and allow restricted settings, then try again", "App info", R.color.dim, tap = steps::appInfo) }
        if (off.isNotEmpty()) {
            list.addView(text("Still off", 15f, R.color.spend_text, 600).apply { setPadding(dp(4), dp(24), 0, dp(4)) })
            list.addView(card(*off.map(::stepRow).toTypedArray(), restricted().takeIf { off.any { !it.popup && !it.extra } }, top = 8))
        }

        if (form.ready) {
            list.addView(heading("Laptop"))
            list.addView(card(
                row("Sync now", syncing ?: "The form ${ago(form.fetchedAt)}, figures ${Figures.last(this)?.let { ago(it.at) } ?: "not yet"}", if (syncing == "Syncing…") "" else "Sync") { sync() },
                row("Connect again", "With a new QR or link from the laptop", "Connect", tap = steps::askLink), top = 8))
        }

        list.addView(heading("Theme"))
        list.addView(choice(listOf("system" to "Phone's", "light" to "Light", "dark" to "Dark"), settings.theme) { settings.theme = it; look(it); recreate() })

        list.addView(heading("Reminders on this phone"))
        val own = settings.reminders.sortedBy { it.at }
        if (own.isNotEmpty()) list.addView(card(*own.map { r -> row(r.text, "${clock(r.at)}, ${days(r.days)}", side = switch(r.on, r.text) { change { settings.reminders = settings.reminders.map { if (it.id == r.id) it.copy(on = !it.on) else it } } }) { edit(r) } }.toTypedArray(), top = 8))
        list.addView(button("Add a reminder", main = false) { edit(null) })

        list.addView(heading("Budgy's reminders"))
        list.addView(card(row("Bills, paydays and the rest", if (settings.budgyOn) "Each day at ${clock(settings.budgyAt)}, when one is due" else "Not notified, still on home", side = switch(settings.budgyOn, "Budgy's reminders") { change { settings.budgyOn = !settings.budgyOn } }, tap = ::budgyTime), top = 8))

        list.addView(heading("Payments"))
        val apps = settings.paymentApps
        list.addView(card(
            row("Payment apps", if (apps.isEmpty()) "None picked" else apps.mapNotNull(settings::name).sorted().joinToString(), "Change", tap = ::pickApps),
            row("What Budgy noticed", "Each time a payment app was closed, and whether it asked", "Show", tap = ::noticed), top = 8))

        list.addView(heading("Voice notes"))
        list.addView(card(row("Fill in amounts from voice", if (!Ears.there(this)) "This phone has no speech reader of its own" else "In ${Ears.LANGUAGES.first { it.first == settings.speech }.second}, on the phone", "Change", tap = { speech(::draw) }), top = 8))

        list.addView(heading("Permissions"))
        val arrow = ImageView(this).apply { setImageResource(R.drawable.ic_down); setColorFilter(getColor(R.color.dim)); rotation = if (open) 180f else 0f }
        list.addView(card(row(if (off.isEmpty()) "All set" else "${on.size} of ${on.size + off.size} on", if (open) "" else on.joinToString { it.name }, side = arrow) { open = !open; draw() }.apply { contentDescription = "Permissions, ${if (open) "open" else "folded"}" },
            *(if (open) on.map(::stepRow) else emptyList()).toTypedArray(), top = 8))

        list.addView(heading("Budgy ${BuildConfig.VERSION_NAME}"))
        val new = Update.ready(this)
        list.addView(card(when {
            !Update.on -> row("Updates", "Not for this build")
            new != null -> updateRow(new)
            else -> row("Up to date", Update.lookedAt(this).let { if (it == 0L) "Not checked yet" else "Checked ${ago(it)}" }, "Check") { check() }
        }, top = 8))
    }

    private fun stepRow(it: Step) = row(it.name, if (it.done) "" else it.why, if (it.done) "On" else "Turn on", if (it.done) R.color.dim else R.color.accent_text) { if (it.say == null) it.open() else ask(it) }

    private var syncing: String? = null   // how the last one here went

    private fun sync() {
        if (syncing == "Syncing…") return
        syncing = "Syncing…"; draw()
        val app = applicationContext
        thread {
            val said = try { Refresh.now(app, all = true); "Everything is up to date" } catch (e: IOException) { e.message }
            Reminders.ring(app)
            runOnUiThread { syncing = said; if (!isDestroyed) draw() }
        }
    }

    private fun check() {
        thread {
            val said = try { if (Update.look(applicationContext) == null) "You have the newest" else null } catch (e: IOException) { e.message }
            runOnUiThread { said?.let { Toast.makeText(applicationContext, it, Toast.LENGTH_LONG).show() }; if (!isDestroyed) draw() }
        }
    }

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
        val sheet = Sheet(this, if (old == null) "New reminder" else "Reminder")
        val words = box("Commute today?", old?.text.orEmpty(), InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES)
        val save = button("Save") {
            val said = words.text.toString().trim()
            if (said.isEmpty()) sheet.wrong("What should it say?")
            else if (picked.isEmpty()) sheet.wrong("Pick at least one day.")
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
        val sheet = Sheet(this, "Budgy's reminders", "Once a day, when one is due")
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
        sheet.fill(button("Open App info") { sheet.dismiss(); step.open() }, button("I've allowed it", main = false) { sheet.dismiss(); step.say?.invoke() }).show()
    }

    // ---------- payments ----------

    private fun pickApps() {
        val picked = settings.paymentApps.toMutableSet()
        val sheet = Sheet(this, "Apps you pay with")
        val list = column(text("Finding your apps…", 16f, R.color.dim).apply { setPadding(dp(4), dp(12), 0, dp(12)) })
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
        val sheet = Sheet(this, "What Budgy noticed")
        val lines = VisitLog.lines(this).map { (at, words) -> row(words, DateUtils.formatDateTime(this, at, DateUtils.FORMAT_SHOW_DATE or DateUtils.FORMAT_SHOW_TIME or DateUtils.FORMAT_ABBREV_ALL)).apply { setPadding(dp(4), dp(8), dp(4), dp(8)); minimumHeight = 0 } }
        sheet.fill(*lines.toTypedArray().ifEmpty { arrayOf(row("Nothing yet", "It needs notification access and usage access.")) }).foot(button("Close", main = false) { sheet.dismiss() }).show()
    }

    private companion object { val WEEK = listOf("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday") }
}
