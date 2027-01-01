package com.lnjstudios.budgy

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.os.Build
import android.text.format.DateUtils
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONException
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import kotlin.concurrent.thread

/** New versions, from the app-release branch on Budgy's GitHub (`./run.sh release` puts them there): latest.json says which is the newest and
 *  its hash. Installed by itself while Budgy is out of sight, where Android allows that; else home offers it. Android takes only one signed with our key. */
class Update(val code: Int, val name: String, private val file: String, private val sha256: String, val news: String) {

    /** Fetches, checks and hands it to Android; throws an IOException worded for the user. Not on the main thread. */
    fun install(context: Context) = synchronized(Update) {
        val apk = File(context.cacheDir, "update.apk")
        if (!apk.exists() || hash(apk) != sha256) {
            connect(file).run { try { inputStream.use { i -> apk.outputStream().use(i::copyTo) } } catch (e: IOException) { throw IOException("The update did not come through. Try again.") } finally { disconnect() } }
            if (hash(apk) != sha256) { apk.delete(); throw IOException("The update came through damaged. Try again.") }
        }
        val about = context.packageManager.getPackageArchiveInfo(apk.path, 0)
        @Suppress("DEPRECATION")
        if (about?.packageName != context.packageName || about.versionCode <= BuildConfig.VERSION_CODE) { apk.delete(); throw IOException("That is not a newer Budgy.") }
        val installer = context.packageManager.packageInstaller
        installer.mySessions.forEach { try { installer.abandonSession(it.sessionId) } catch (e: SecurityException) { /* already done */ } }
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(context.packageName); setSize(apk.length())
            if (Build.VERSION.SDK_INT >= 31) setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
            if (Build.VERSION.SDK_INT >= 33) setPackageSource(PackageInstaller.PACKAGE_SOURCE_OTHER)
        }
        prefs(context).edit().putInt("tried", code).remove("wrong").apply()
        installer.openSession(installer.createSession(params)).use { s ->
            s.openWrite("budgy", 0, apk.length()).use { o -> apk.inputStream().use { it.copyTo(o) }; s.fsync(o) }
            s.commit(PendingIntent.getBroadcast(context, 0, Intent(context, UpdateReceiver::class.java), PendingIntent.FLAG_UPDATE_CURRENT or if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0).intentSender)
        }
    }

    companion object {
        /** Debug builds look nowhere, unless built with -PupdatesAt. */
        val on get() = BuildConfig.UPDATES.isNotEmpty()
        private fun prefs(context: Context) = context.getSharedPreferences("update", Context.MODE_PRIVATE)
        fun lookedAt(context: Context) = prefs(context).getLong("at", 0)
        /** Why the last try did not go through. */
        fun wrong(context: Context): String? = prefs(context).getString("wrong", null)
        fun failed(context: Context, why: String) = prefs(context).edit().putString("wrong", why).apply()

        /** The newer version last heard of, or null. */
        fun ready(context: Context): Update? = prefs(context).getString("latest", null)?.let(::read)?.takeIf { it.code > BuildConfig.VERSION_CODE }

        fun read(json: String): Update? = try {
            JSONObject(json).let { Update(it.getInt("code"), it.getString("name"), it.getString("file"), it.getString("sha256").lowercase(), it.optString("news")) }.takeIf { Regex("[\\w-][\\w.-]*\\.apk").matches(it.file) }
        } catch (e: JSONException) { null }

        /** Asks GitHub. Not on the main thread. */
        fun look(context: Context): Update? {
            val c = connect("latest.json")
            val said = try { c.inputStream.bufferedReader().use { it.readText() } } catch (e: IOException) { throw IOException("GitHub did not answer. Try again later.") } finally { c.disconnect() }
            read(said) ?: throw IOException("GitHub sent something that is not a version of Budgy.")
            prefs(context).edit().putString("latest", said).putLong("at", System.currentTimeMillis()).apply()
            return ready(context)
        }

        /** From the hourly job: look a few times a day, and install when nobody is looking at Budgy. Each version is tried once this way. */
        fun byItself(context: Context) {
            if (!on) return
            try {
                val new = if (System.currentTimeMillis() - lookedAt(context) > 5 * DateUtils.HOUR_IN_MILLIS) look(context) else ready(context)
                if (new != null && Screen.shown == 0 && prefs(context).getInt("tried", 0) != new.code && Build.VERSION.SDK_INT >= 31 && context.packageManager.canRequestPackageInstalls()) new.install(context)
            } catch (e: IOException) { /* next time */ }
        }

        private fun connect(file: String) = (URL("${BuildConfig.UPDATES}/$file").openConnection() as HttpURLConnection).apply { connectTimeout = 15_000; readTimeout = 30_000 }

        fun hash(file: File) = MessageDigest.getInstance("SHA-256").let { d ->
            file.inputStream().use { i -> val b = ByteArray(65_536); while (true) { val n = i.read(b); if (n < 0) break; d.update(b, 0, n) } }
            d.digest().joinToString("") { "%02x".format(it) }
        }
    }
}

/** A new version to take now; asked for afresh first, as it may have been replaced since. */
fun Screen.updateRow(new: Update): LinearLayout {
    var line: LinearLayout? = null
    fun about(words: String) { ((line!!.getChildAt(0) as LinearLayout).getChildAt(1) as TextView).text = words }
    line = row("Budgy ${new.name} is ready", Update.wrong(this) ?: new.news.ifEmpty { "Budgy closes while it installs" }, "Update") {
        about("Getting it. Budgy closes by itself while it installs…")
        val app = applicationContext
        thread { try { (try { Update.look(app) } catch (e: IOException) { null } ?: new).install(app) } catch (e: IOException) { Update.failed(app, e.message!!); runOnUiThread { about(e.message!!) } } }
    }
    return line
}

/** What Android says of an install. When it went through, Budgy is already gone and started afresh. */
class UpdateReceiver : BroadcastReceiver() {
    @Suppress("DEPRECATION")
    override fun onReceive(context: Context, intent: Intent) {
        when (val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            PackageInstaller.STATUS_SUCCESS -> Unit
            PackageInstaller.STATUS_PENDING_USER_ACTION -> if (Screen.shown > 0) intent.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)?.let { context.startActivity(it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
            PackageInstaller.STATUS_FAILURE_ABORTED -> Update.failed(context, "Not installed.")
            PackageInstaller.STATUS_FAILURE_BLOCKED -> Update.failed(context, "Android blocked it: Play Protect, most likely. Install this one with adb.")
            else -> Update.failed(context, "Android did not install it: ${intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE) ?: status}")
        }
    }
}
