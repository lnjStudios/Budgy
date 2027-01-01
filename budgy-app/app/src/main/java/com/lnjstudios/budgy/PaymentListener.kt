package com.lnjstudios.budgy

import android.app.Notification
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Handler
import android.os.HandlerThread
import android.os.PowerManager
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification

/** Reads the picked payment apps' notifications, and notices when one of them is closed (small UPI payments may
 *  bring no alert at all). Android keeps a notification listener running, so no permanent notification is needed. */
class PaymentListener : NotificationListenerService() {
    private var thread: HandlerThread? = null
    private var handler: Handler? = null
    private var seenTo = 0L
    private lateinit var visits: Visits
    private var bell: Bell? = null

    private val screen = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            handler?.removeCallbacks(look)
            handler?.post(look)   // once more as the screen goes off, then not until it is on again
        }
    }

    override fun onListenerConnected() {
        if (thread != null) return
        // The phone may have stopped Budgy in the middle of a payment: go over the last minutes again.
        seenTo = maxOf(System.currentTimeMillis() - 10 * 60_000, VisitLog.doneTo(this))
        visits = Visits { Settings(this).paymentApps }
        VisitLog.add(this, "Budgy started watching")
        thread = HandlerThread("payment-apps").also { it.start(); handler = Handler(it.looper) }
        registerReceiver(screen, IntentFilter(Intent.ACTION_SCREEN_ON).apply { addAction(Intent.ACTION_SCREEN_OFF) })
        handler?.post(look)
        bell = Bell(applicationContext).also { it.start() }
    }

    override fun onListenerDisconnected() = stop()
    override fun onDestroy() { stop(); super.onDestroy() }

    private fun stop() {
        val running = thread ?: return
        unregisterReceiver(screen)
        handler?.removeCallbacksAndMessages(null)
        running.quitSafely()
        bell?.stop(); bell = null
        thread = null; handler = null
    }

    override fun onNotificationPosted(sbn: StatusBarNotification) {
        if (sbn.packageName == packageName || sbn.packageName !in Settings(this).paymentApps) return
        if (sbn.notification.flags and Notification.FLAG_GROUP_SUMMARY != 0) return
        val extras = sbn.notification.extras
        val title = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString().orEmpty()
        val text = (extras.getCharSequence(Notification.EXTRA_BIG_TEXT) ?: extras.getCharSequence(Notification.EXTRA_TEXT))?.toString().orEmpty()
        val all = "$title\n$text".trim()
        // These apps also advertise: no amount, no question.
        if (Alerts.isPayment(all) && Alerts.amount(all) != null) Notices.payment(this, "app", appName(sbn.packageName), all)
    }

    private val look = object : Runnable {
        override fun run() {
            try { check() } catch (e: SecurityException) { /* usage access not given */ }
            if (visits.going || getSystemService(PowerManager::class.java).isInteractive) handler?.postDelayed(this, 2_000)
        }
    }

    private fun check() {
        val now = System.currentTimeMillis()
        if (seenTo > now) seenTo = now   // the clock was put back
        val events = getSystemService(UsageStatsManager::class.java).queryEvents(seenTo + 1, now) ?: return
        val event = UsageEvents.Event()
        while (events.getNextEvent(event)) {
            seenTo = maxOf(seenTo, event.timeStamp)
            visits.ended(event.timeStamp)?.let(::over)
            when (event.eventType) {
                UsageEvents.Event.ACTIVITY_RESUMED -> visits.shown(event.packageName, event.timeStamp)?.let(::over)
                UsageEvents.Event.ACTIVITY_PAUSED -> visits.hidden(event.timeStamp, event.packageName)
                UsageEvents.Event.SCREEN_NON_INTERACTIVE -> visits.hidden(event.timeStamp)
            }
        }
        visits.ended(now)?.let(::over)
    }

    private fun over(v: Visits.Visit) {
        val said = when {
            v.to - v.from < 3_000 -> "not asked: only a look"
            Notices.askedSince(this, v.from) -> "not asked: its alert already did"
            else -> { Notices.appClosed(this, appName(v.app)); "asked" }
        }
        VisitLog.add(this, "${appName(v.app)}, ${(v.to - v.from) / 1000} s · $said", v.to)
    }

    private fun appName(app: String) = try {
        packageManager.getApplicationLabel(packageManager.getApplicationInfo(app, 0)).toString()
    } catch (e: android.content.pm.PackageManager.NameNotFoundException) { app }

    companion object {
        /** Some phones stop the listener and do not start it again by themselves. */
        fun wake(context: Context) = try { requestRebind(ComponentName(context, PaymentListener::class.java)) } catch (e: RuntimeException) { /* no notification access yet */ }
    }
}

/** What was seen of the payment apps and whether Budgy asked: Settings shows it, to find out why one was missed. */
object VisitLog {
    private const val KEEP = 40
    private fun prefs(context: Context) = context.getSharedPreferences("visits", Context.MODE_PRIVATE)
    fun doneTo(context: Context) = prefs(context).getLong("to", 0)
    fun lines(context: Context) = prefs(context).getString("lines", null)?.lines().orEmpty().map { it.substringBefore('\t').toLong() to it.substringAfter('\t') }

    @Synchronized fun add(context: Context, words: String, to: Long? = null) {
        val all = listOf("${to ?: System.currentTimeMillis()}\t$words") + prefs(context).getString("lines", null)?.lines().orEmpty()
        prefs(context).edit().putString("lines", all.take(KEEP).joinToString("\n")).apply { if (to != null) putLong("to", to) }.apply()
    }
}
