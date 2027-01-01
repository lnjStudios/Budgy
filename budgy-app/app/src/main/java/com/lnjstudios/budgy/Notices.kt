package com.lnjstudios.budgy

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import org.json.JSONArray
import org.json.JSONObject

/** One question or reminder still open. `alert`: the bank's text for the form. `kind`: closed, payment, reminder or budgy. */
data class Notice(val id: Int, val kind: String, val title: String, val text: String, val alert: String = "", val at: Long = System.currentTimeMillis())

/** The notifications. Each is kept here until its form is saved or skipped, or Dismiss is tapped: swiped away, or lost to a
 *  restart of the phone, it comes back. */
object Notices {
    private const val GROUP = 1001
    const val BUDGY = 1004
    private val OLD = listOf("payments", "bubble", "budgy")   // channels up to 0.8: with a dot, bubbles and live chips
    private val twins = Twins()

    /** `source`: "sms" or "app". `from`: who said so, on the first line for the form to tell the account by. */
    @Synchronized fun payment(context: Context, source: String, from: String, text: String) {
        val now = System.currentTimeMillis()
        if (!twins.isNew(source, text, now)) return
        val amount = Alerts.amount(text)
        // "Used Google Pay" a moment ago was this payment: it gets the amount, and a form already open takes it in.
        val id = all(context).find { it.kind == "closed" && it.alert.isEmpty() && now - it.at < 10 * 60_000 }?.id
        show(context, Notice(id ?: fresh(now), if (id != null) "closed" else "payment", if (amount != null) "₹$amount paid. What was it for?" else "What was this payment for?", "$from: $text", "$from\n$text", now))
    }

    /** One such question at a time; never in place of one that has since got its amount. */
    @Synchronized fun appClosed(context: Context, app: String) {
        val now = System.currentTimeMillis()
        show(context, Notice(all(context).find { it.kind == "closed" && it.alert.isEmpty() }?.id ?: fresh(now), "closed", "Used $app", "Made a payment? Tap to add it.", at = now))
    }

    /** A payment's own alert has asked since then. */
    fun askedSince(context: Context, time: Long) = twins.anySince(time) || all(context).any { it.alert.isNotEmpty() && it.at >= time }

    fun reminder(context: Context, r: Reminder) = show(context, Notice(2_000_000 + (r.id.hashCode() and 0xFFFF), "reminder", r.text, "Tap to add a spend."))

    /** All of Budgy's that are showing, in one: it opens Today, where they are listed. Quietly corrected when only some are done. */
    @Synchronized fun budgy(context: Context, due: List<Figures.Due>, new: Boolean) {
        val lines = due.joinToString("\n") { it.title + (it.amount?.let { a -> " · " + inr(a) } ?: "") + " · " + dayWords(it.day) }
        val shown = all(context).find { it.id == BUDGY }
        if (new || (shown != null && shown.text != lines)) show(context, Notice(BUDGY, "budgy", if (due.size == 1) due[0].title else "${due.size} reminders", lines), quiet = !new)
    }

    /** Sync to phone was pressed while Budgy was closed: said, and gone by itself. */
    fun synced(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel("synced", "Synced with Budgy", NotificationManager.IMPORTANCE_HIGH).apply { setShowBadge(false); setSound(null, null) })
        manager.notify(1005, Notification.Builder(context, "synced").setSmallIcon(R.drawable.ic_notify).setColor(context.getColor(R.color.brand))
            .setContentTitle("Synced").setContentText("Everything is up to date").setTimeoutAfter(6_000).setAutoCancel(true)
            .setContentIntent(PendingIntent.getActivity(context, 1005, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)).build())
    }

    /** What still waits for the form, latest first. */
    fun waiting(context: Context) = all(context).filter { it.kind != "budgy" }.sortedByDescending { it.at }

    /** The bank's text for one, as it is now: an SMS may have come since its form was opened. */
    fun alert(context: Context, id: Int) = all(context).find { it.id == id }?.alert

    @Synchronized fun done(context: Context, id: Int) {
        keep(context, all(context).filter { it.id != id })
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.cancel(id)
        if (waiting(context).isEmpty()) manager.cancel(GROUP)
    }

    /** Puts back, without a sound, those that are gone from the shade but still open. */
    @Synchronized fun again(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java)
        val there = manager.activeNotifications.filter { it.notification.channelId !in OLD }.map { it.id }.toSet()
        all(context).filter { it.id !in there }.forEach { post(context, it, quiet = true) }
        if (manager.notificationChannels.any { it.id in OLD }) {
            OLD.forEach(manager::deleteNotificationChannel)
            context.getSystemService(android.content.pm.ShortcutManager::class.java).removeAllDynamicShortcuts()
        }
    }

    // ---------- kept ----------

    private fun prefs(context: Context) = context.getSharedPreferences("notices", Context.MODE_PRIVATE)
    private fun all(context: Context): List<Notice> = prefs(context).getString("all", null)?.let(::read).orEmpty()
    private fun keep(context: Context, all: List<Notice>) = prefs(context).edit().putString("all", write(all)).apply()
    private fun fresh(now: Long) = 2_000 + (now / 100 % 1_000_000).toInt()

    fun write(all: List<Notice>) = JSONArray(all.map { JSONObject().put("id", it.id).put("kind", it.kind).put("title", it.title).put("text", it.text).put("alert", it.alert).put("at", it.at) }).toString()
    fun read(json: String) = JSONArray(json).let { a -> List(a.length()) { a.getJSONObject(it) } }
        .map { Notice(it.getInt("id"), it.getString("kind"), it.getString("title"), it.getString("text"), it.getString("alert"), it.getLong("at")) }

    // ---------- shown ----------

    @Synchronized private fun show(context: Context, n: Notice, quiet: Boolean = false) {
        keep(context, all(context).filter { it.id != n.id } + n)
        post(context, n, quiet)
    }

    private fun post(context: Context, n: Notice, quiet: Boolean) {
        val manager = context.getSystemService(NotificationManager::class.java)
        val group = if (n.kind == "budgy") "budgy" else "payments"
        val channel = if (n.kind == "budgy") "told" else "ask"
        // No dot on the app's icon. Android fixes that when a channel is made, so these replace the older ones (OLD).
        manager.createNotificationChannel((if (channel == "told") NotificationChannel(channel, "Budgy's reminders", NotificationManager.IMPORTANCE_DEFAULT)
            else NotificationChannel(channel, "Payments and reminders", NotificationManager.IMPORTANCE_HIGH)).apply { setShowBadge(false) })
        fun open(what: Intent, code: Int) = PendingIntent.getActivity(context, code, what, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        fun action(words: String, does: PendingIntent) = Notification.Action.Builder(null, words, does).build()
        val b = Notification.Builder(context, channel)
            .setSmallIcon(R.drawable.ic_notify).setColor(context.getColor(R.color.brand)).setContentTitle(n.title).setContentText(n.text.lines().first())
            .setStyle(Notification.BigTextStyle().bigText(n.text))
            .setVisibility(Notification.VISIBILITY_PRIVATE).setGroup(group).setWhen(n.at).setShowWhen(true)
            .setOngoing(true).setDeleteIntent(tell(context, NoticeReceiver.SWIPED, n.id))
            .setContentIntent(open(if (n.kind == "budgy") Intent(context, TodayActivity::class.java) else FormActivity.intent(context, n.alert, n.id), n.id))
        if (n.kind != "budgy") b.addAction(action("Voice note", open(VoiceActivity.intent(context, n.id).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), n.id)))
        b.addAction(action(if (n.kind == "closed" && n.alert.isEmpty()) "Didn't pay" else "Dismiss", tell(context, NoticeReceiver.DISMISS, n.id)))
        // A sound only from the summary, and that one never makes any.
        if (quiet) b.setGroupAlertBehavior(Notification.GROUP_ALERT_SUMMARY)
        manager.notify(n.id, b.build())
        // Our own heading for the group: Android's own, once tapped, clears every payment under it.
        if (group == "payments") manager.notify(GROUP, Notification.Builder(context, channel)
            .setSmallIcon(R.drawable.ic_notify).setColor(context.getColor(R.color.brand)).setContentTitle("Payments to add")
            .setGroup(group).setGroupSummary(true).setOngoing(true).setGroupAlertBehavior(Notification.GROUP_ALERT_CHILDREN)
            .setContentIntent(PendingIntent.getActivity(context, GROUP, Intent(context, TodayActivity::class.java), PendingIntent.FLAG_IMMUTABLE))
            .build())
    }

    private fun tell(context: Context, what: String, id: Int) = PendingIntent.getBroadcast(context, id, Intent(context, NoticeReceiver::class.java).setAction(what).putExtra("id", id), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
}

class NoticeReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == DISMISS) Notices.done(context, intent.getIntExtra("id", 0)) else Notices.again(context)
    }

    companion object { const val DISMISS = "dismiss"; const val SWIPED = "swiped" }
}
