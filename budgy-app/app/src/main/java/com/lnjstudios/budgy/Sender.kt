package com.lnjstudios.budgy

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.os.Build
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/** Hands waiting entries on, oldest first, once there is internet; Android runs it again after a failure or a restart.
 *  Telegram is only today's pipe: `deliver` is the one function direct sync replaces. */
class Sender : JobService() {
    /** Each run's own: Android uses one service for several, and one it stopped must not stop the next. */
    private class Run { @Volatile var stopped = false }
    private var now = Run()

    override fun onStartJob(params: JobParameters): Boolean {
        val mine = Run().also { now = it }
        Thread { val again = run(mine); if (!mine.stopped) jobFinished(params, again); sent?.invoke() }.start()
        return true
    }

    override fun onStopJob(params: JobParameters): Boolean { now.stopped = true; return true }

    /** True when it should be tried again by itself. */
    private fun run(mine: Run): Boolean = synchronized(LOCK) {   // a new save restarts the job: never two sending at once
        val store = Store.of(this)
        for (entry in store.waiting()) {
            if (mine.stopped) return true
            try {
                deliver(entry)
                store.sent(entry.id)
                entry.file?.let { File(Notes.folder(this), it).delete() }
            } catch (e: Refused) {
                store.failed(entry.id, e.message!!)   // asking again will not help: tried again when the app is opened
                return false
            } catch (e: IOException) {
                android.util.Log.i("Budgy", "not sent: $e")
                store.failed(entry.id, if (e is Busy) "Telegram is busy, trying again soon" else "Waiting for the internet")
                return true
            }
        }
        false
    }

    private fun deliver(entry: Entry) {
        val token = FormPage(this).token ?: throw Refused("The form has no bot token. Update it from Budgy.")
        val c = URL("${BuildConfig.TELEGRAM}/bot$token/${if (entry.file == null) "sendMessage" else if (entry.mime == "audio/ogg") "sendVoice" else "sendDocument"}").openConnection() as HttpURLConnection
        try {
            c.connectTimeout = 15_000; c.readTimeout = if (entry.file == null) 15_000 else 60_000
            c.requestMethod = "POST"; c.doOutput = true
            if (entry.file == null) {
                val form = listOf("chat_id" to entry.chat, "text" to entry.body).joinToString("&") { (k, v) -> k + "=" + URLEncoder.encode(v, "UTF-8") }
                c.outputStream.use { it.write(form.toByteArray()) }
            } else upload(c, entry, File(Notes.folder(this), entry.file))
            when (val code = c.responseCode) {
                200 -> Unit
                401, 404 -> throw Refused("Telegram refused the bot token")
                429, in 500..599 -> throw Busy()
                else -> throw Refused("Telegram refused it ($code)")
            }
        } finally { c.disconnect() }
    }

    /** A bill goes as a file, not a photo: Telegram shrinks photos until small print is gone. */
    private fun upload(c: HttpURLConnection, entry: Entry, file: File) {
        if (!file.exists()) throw Refused("Its file is gone from this phone")
        val line = "budgy" + entry.id.replace("-", "")
        val head = listOf("chat_id" to entry.chat, "caption" to entry.body).joinToString("") { (k, v) -> "--$line\r\nContent-Disposition: form-data; name=\"$k\"\r\n\r\n$v\r\n" } +
            "--$line\r\nContent-Disposition: form-data; name=\"${if (entry.mime == "audio/ogg") "voice" else "document"}\"; filename=\"${if (entry.mime == "audio/ogg") "voice" else "bill"}.${file.extension}\"\r\nContent-Type: ${entry.mime}\r\n\r\n"
        val tail = "\r\n--$line--\r\n"
        c.setRequestProperty("Content-Type", "multipart/form-data; boundary=$line")
        c.setFixedLengthStreamingMode(head.toByteArray().size + file.length() + tail.length)
        c.outputStream.use { o -> o.write(head.toByteArray()); file.inputStream().use { it.copyTo(o) }; o.write(tail.toByteArray()) }
    }

    private class Refused(why: String) : Exception(why)
    private class Busy : IOException()

    companion object {
        private val LOCK = Any()
        /** Home, while it is in sight: told after each run. Not on the main thread. */
        @Volatile var sent: (() -> Unit)? = null

        fun start(context: Context) {
            if (Store.of(context).waiting().isEmpty()) return
            val job = JobInfo.Builder(1, ComponentName(context, Sender::class.java))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setBackoffCriteria(30_000, JobInfo.BACKOFF_POLICY_EXPONENTIAL)
                .setPersisted(true)
            if (Build.VERSION.SDK_INT >= 31) job.setExpedited(true)
            val jobs = context.getSystemService(JobScheduler::class.java)
            if (jobs.schedule(job.build()) != JobScheduler.RESULT_SUCCESS && Build.VERSION.SDK_INT >= 31)
                jobs.schedule(job.setExpedited(false).build())   // out of the day's fast runs: an ordinary one
        }
    }
}
