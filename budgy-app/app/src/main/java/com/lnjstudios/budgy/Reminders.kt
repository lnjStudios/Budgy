package com.lnjstudios.budgy

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import org.json.JSONArray
import org.json.JSONObject
import java.util.Calendar
import java.util.UUID

/** One of the phone's own reminders. `at`: minutes after midnight. `days`: Calendar.SUNDAY (1) to SATURDAY (7). */
data class Reminder(val id: String = UUID.randomUUID().toString(), val text: String, val at: Int, val days: Set<Int>, val on: Boolean = true) {
    fun next(after: Long): Long? = if (!on) null else (0..7).firstNotNullOfOrNull { ahead ->
        Calendar.getInstance().apply {
            timeInMillis = after
            add(Calendar.DATE, ahead)
            set(Calendar.HOUR_OF_DAY, at / 60); set(Calendar.MINUTE, at % 60); set(Calendar.SECOND, 0); set(Calendar.MILLISECOND, 0)
        }.takeIf { it.timeInMillis > after && it.get(Calendar.DAY_OF_WEEK) in days }?.timeInMillis
    }
}

/** Rings the phone's own reminders, and once a day Budgy's (from the last figures the laptop sent). One alarm, for
 *  whichever is next. Also what runs after a restart, which drops alarms. */
class Reminders : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        ring(context)
        PaymentListener.wake(context)
        Sender.start(context)
        Refresh.plan(context)
    }

    companion object {
        private const val LATE = 3 * 60 * 60_000L   // the phone was off: ring what was missed within this
        private val EVERY_DAY = (Calendar.SUNDAY..Calendar.SATURDAY).toSet()

        /** Those whose time came after `last`, up to `now`. */
        fun due(all: List<Reminder>, last: Long, now: Long): List<Reminder> {
            val since = if (last > now) now else maxOf(last, now - LATE)
            return all.filter { r -> r.next(since)?.let { it <= now } == true }
        }

        /** Shows what is due and sets the alarm for the next. */
        @Synchronized fun ring(context: Context) {
            val settings = Settings(context)
            val now = System.currentTimeMillis()
            due(settings.reminders, settings.rangAt, now).forEach { Notices.reminder(context, it) }
            settings.rangAt = now
            Notices.again(context)
            budgys(context, settings)
            val next = (settings.reminders + Reminder("budgy", "", settings.budgyAt, EVERY_DAY, settings.budgyOn)).mapNotNull { it.next(now) }.minOrNull()
            val alarms = context.getSystemService(AlarmManager::class.java)
            val alarm = PendingIntent.getBroadcast(context, 0, Intent(context, Reminders::class.java), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
            when {
                next == null -> alarms.cancel(alarm)
                Build.VERSION.SDK_INT < 31 || alarms.canScheduleExactAlarms() -> alarms.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, next, alarm)
                else -> alarms.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, next, alarm)
            }
        }

        /** Budgy's own: told when each starts to show and again on its day, never twice for the same. */
        private fun budgys(context: Context, settings: Settings) {
            val c = Calendar.getInstance()
            val minutes = c.get(Calendar.HOUR_OF_DAY) * 60 + c.get(Calendar.MINUTE)
            if (!settings.budgyOn || minutes !in settings.budgyAt..maxOf(settings.budgyAt + 60, 21 * 60)) return   // not in the night
            val today = Figures.day(c.timeInMillis)
            val showing = FormPage(context).reminders(Figures.last(context)).filter { it.from <= today }
            val told = settings.told
            val stages = showing.associateBy { it.key + if (it.day <= today) "@day" else "@soon" }
            if (stages.keys != told) settings.told = stages.keys
            if (showing.isEmpty()) Notices.done(context, Notices.BUDGY) else Notices.budgy(context, showing, new = stages.keys.any { it !in told })
        }

        fun read(json: String): List<Reminder> = JSONArray(json).let { a -> List(a.length()) { a.getJSONObject(it) } }.map { o ->
            Reminder(o.getString("id"), o.getString("text"), o.getInt("at"), o.getJSONArray("days").let { d -> List(d.length()) { d.getInt(it) } }.toSet(), o.getBoolean("on"))
        }
        fun write(all: List<Reminder>) = JSONArray(all.map { JSONObject().put("id", it.id).put("text", it.text).put("at", it.at).put("days", JSONArray(it.days)).put("on", it.on) }).toString()
    }
}
