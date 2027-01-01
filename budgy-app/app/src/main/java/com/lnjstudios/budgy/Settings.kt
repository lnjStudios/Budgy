package com.lnjstudios.budgy

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import java.util.Calendar

class Settings(private val context: Context) {
    private val prefs = context.getSharedPreferences("settings", Context.MODE_PRIVATE)

    /** Package names. Until some are picked, the well-known ones that are installed. */
    var paymentApps: Set<String>
        get() = prefs.getStringSet("payment_apps", null) ?: KNOWN.filterTo(mutableSetOf()) { context.packageManager.getLaunchIntentForPackage(it) != null }
        set(value) = prefs.edit().putStringSet("payment_apps", value).apply()

    /** The phone's own. Up to 0.1 there was one, the commute: it becomes the first. */
    var reminders: List<Reminder>
        get() = prefs.getString("reminders", null)?.let(Reminders::read)
            ?: if (!prefs.getBoolean("commute", false)) emptyList() else listOf(Reminder("commute", "Commute today?", prefs.getInt("commute_at", 10 * 60),
                prefs.getStringSet("commute_days", null)?.map(String::toInt)?.toSet() ?: WEEKDAYS))
        set(value) = prefs.edit().putString("reminders", Reminders.write(value)).apply()

    /** Up to when reminders have been rung. */
    var rangAt: Long
        get() = prefs.getLong("rang_at", System.currentTimeMillis())
        set(value) = prefs.edit().putLong("rang_at", value).apply()

    /** Budgy's own reminders, notified once a day at `budgyAt` (minutes after midnight). */
    var budgyOn: Boolean
        get() = prefs.getBoolean("budgy", true)
        set(value) = prefs.edit().putBoolean("budgy", value).apply()
    var budgyAt: Int
        get() = prefs.getInt("budgy_at", 9 * 60)
        set(value) = prefs.edit().putInt("budgy_at", value).apply()
    var told: Set<String>
        get() = prefs.getStringSet("told", null).orEmpty()
        set(value) = prefs.edit().putStringSet("told", value).apply()

    /** "system", "light" or "dark". */
    var theme: String
        get() = prefs.getString("theme", null) ?: "system"
        set(value) = prefs.edit().putString("theme", value).apply()

    /** The language the phone reads voice notes in, for the amount. */
    var speech: String
        get() = prefs.getString("speech", null) ?: "en-IN"
        set(value) = prefs.edit().putString("speech", value).apply()

    /** The first-run setup has been gone through (or skipped). */
    var welcomed: Boolean
        get() = prefs.getBoolean("welcomed", false)
        set(value) = prefs.edit().putBoolean("welcomed", value).apply()

    /** The person says the phone lets Budgy run in the background. */
    var batterySaid: Boolean
        get() = prefs.getBoolean("battery_said", false)
        set(value) = prefs.edit().putBoolean("battery_said", value).apply()

    /** What an app is called; null when it is not installed. */
    fun name(app: String): String? = try { context.packageManager.run { getApplicationLabel(getApplicationInfo(app, 0)).toString() } } catch (e: PackageManager.NameNotFoundException) { null }

    fun picture(app: String) = try { context.packageManager.getApplicationIcon(app) } catch (e: PackageManager.NameNotFoundException) { null }

    /** Slow (it opens every app on the phone): never on the main thread. Every app with an icon: package to name, by name. */
    fun installed(): List<Pair<String, String>> {
        val pm = context.packageManager
        return pm.queryIntentActivities(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER), 0)
            .map { it.activityInfo.packageName to it.loadLabel(pm).toString() }
            .filter { it.first != context.packageName }.distinctBy { it.first }.sortedBy { it.second.lowercase() }
    }

    companion object {
        val WEEKDAYS = (Calendar.MONDAY..Calendar.FRIDAY).toSet()
        private val KNOWN = listOf(
            "com.google.android.apps.nbu.paisa.user",   // Google Pay
            "com.phonepe.app", "net.one97.paytm", "in.org.npci.upiapp" /* BHIM */, "com.dreamplug.androidapp" /* CRED */,
        )
    }
}
