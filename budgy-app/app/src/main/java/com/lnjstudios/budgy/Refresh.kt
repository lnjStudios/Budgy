package com.lnjstudios.budgy

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.text.format.DateUtils
import java.io.IOException

/** Asks the laptop for today's figures and reminders every hour, whenever it can be reached; the form too, when it has changed. */
class Refresh : JobService() {
    override fun onStartJob(params: JobParameters): Boolean {
        Thread {
            PaymentListener.wake(this)
            try { now(this) } catch (e: IOException) { /* the laptop is off: the last figures stay */ }
            Reminders.ring(this)
            Update.byItself(this)
            jobFinished(params, false)
        }.start()
        return true
    }

    override fun onStopJob(params: JobParameters) = false

    companion object {
        /** The front page, while it is in sight: told after each. Not on the main thread. */
        @Volatile var done: (() -> Unit)? = null

        /** Throws an IOException worded for the user. Not on the main thread. `all`: the form even if it has not changed. */
        @Synchronized fun now(context: Context, all: Boolean = false) {
            val form = FormPage(context)
            if (!form.ready) return
            try {
                if (all) form.fetch()
                // With Tailscale off the figures stay as they were, but the form can still come.
                val wrong = try { Figures.keep(context, form.today()); null } catch (e: IOException) { e }
                if (!all && form.behind) form.fetch()
                wrong?.let { throw it }
            } finally { done?.invoke() }
        }

        fun plan(context: Context) {
            val jobs = context.getSystemService(JobScheduler::class.java)
            if (jobs.getPendingJob(2) != null) return
            jobs.schedule(JobInfo.Builder(2, ComponentName(context, Refresh::class.java))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPeriodic(DateUtils.HOUR_IN_MILLIS).setPersisted(true).build())
        }
    }
}
