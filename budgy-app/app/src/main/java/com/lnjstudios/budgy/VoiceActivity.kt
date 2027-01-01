package com.lnjstudios.budgy

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.TextView

/** A notification's Say it: records as soon as it opens, until Stop. The form has a button to hold instead. */
class VoiceActivity : Screen() {
    private lateinit var body: LinearLayout
    private lateinit var foot: LinearLayout
    private val mic by lazy { Mic(this) }
    private val notice get() = intent.getIntExtra(NOTICE, 0)
    private val alert get() = Notices.alert(this, notice).orEmpty()

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        foot = column().apply { setPadding(dp(20), 0, dp(20), dp(16)) }
        page(foot).apply { addView(head("Say it")); body = column(); addView(body) }
        when {
            Build.VERSION.SDK_INT < 29 -> say("Voice notes need Android 10 or later.")
            FormPage(this).whose() == null -> say("Connect this phone to Budgy in Settings first.")
            allowed() -> record()
            else -> { say("Budgy needs the microphone for this."); requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1) }
        }
    }

    private fun allowed() = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    override fun onRequestPermissionsResult(code: Int, permissions: Array<String>, results: IntArray) {
        if (allowed()) record()
        else { say("Without the microphone Budgy cannot hear you. It can be allowed in App info > Permissions."); foot.addView(button("Open App info", main = false) { Steps(this) {}.appInfo() }) }
    }

    /** Leaving stops the recording, and keeps it. */
    override fun onPause() { if (!isFinishing) stop(); super.onPause() }
    override fun onDestroy() { mic.stop(); if (isFinishing) mic.file.delete(); Ears.rest(); super.onDestroy() }

    private fun say(words: String) { body.removeAllViews(); foot.removeAllViews(); body.addView(text(words, 17f, R.color.dim).apply { setPadding(dp(4), dp(24), dp(4), 0) }) }

    private fun record() {
        if (!mic.start()) { say(Mic.BUSY); again(); return }
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val time = text("0:00", 56f, weight = 600).apply { gravity = Gravity.CENTER }
        val loud = column()
        body.removeAllViews(); foot.removeAllViews()
        body.addView(card(text("Listening", 16f, R.color.accent_text, 600).apply { gravity = Gravity.CENTER }, time, loud, top = 28).apply { setPadding(dp(24), dp(28), dp(24), dp(28)) })
        alert.lines().getOrNull(1)?.let { body.addView(text("About: ${it.take(90)}", 15f, R.color.dim).apply { setPadding(dp(4), dp(16), dp(4), 0) }) }
        body.addView(text("Like “lunch 150 from SBI, chai 20 in cash”. Any language.", 16f, R.color.dim).apply { gravity = Gravity.CENTER; setPadding(dp(8), dp(24), dp(8), 0) })
        foot.addView(button("Stop") { stop() })
        tick(time, loud)
    }

    private fun tick(time: TextView, loud: LinearLayout) {
        val level = mic.loud() ?: return
        time.text = Mic.clock(mic.seconds)
        loud.removeAllViews(); loud.addView(meter(level, false))
        if (mic.seconds >= Mic.LONGEST) stop() else time.postDelayed({ tick(time, loud) }, 120)
    }

    private fun stop() {
        if (!mic.on) return
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val seconds = mic.stop()
        if (seconds == null) { say("That was too short."); again() }
        else heard(mic.file, seconds, alert) { if (it) saved(notice) else if (!isDestroyed) { say("Nothing was kept."); again() } }
    }

    private fun again() = foot.addView(button("Record again") { record() })

    companion object {
        const val NOTICE = "notice"
        fun intent(context: Context, notice: Int = 0) = Intent(context, VoiceActivity::class.java).setData(Uri.parse("budgy:voice/$notice")).putExtra(NOTICE, notice)
    }
}

/** The languages this phone's own speech model can take, to pick one and fetch it. */
fun Screen.speech(changed: () -> Unit) {
    val settings = Settings(this)
    val sheet = Sheet(this, "Fill in amounts from voice", "Android's own speech reader does it on the phone. The laptop still listens to the note itself.")
    val list = column(text("Asking Android…", 16f, R.color.dim).apply { setPadding(dp(4), dp(12), 0, dp(12)) })
    sheet.fill(list).foot(button("Close", main = false) { sheet.dismiss() })
    sheet.setOnDismissListener { changed() }
    fun draw() {
        Ears.languages(this) { on, can ->
        if (isDestroyed || !sheet.isShowing) return@languages
        list.removeAllViews()
        val all = Ears.LANGUAGES.filter { it.first in on || it.first in can }
        if (all.isEmpty()) list.addView(text("This phone has none for English, Hindi or Bengali. Type the amount after recording, or leave it to the laptop.", 16f, R.color.dim))
        all.forEach { (key, name) ->
            val here = key in on
            var line: LinearLayout? = null
            line = row(name, if (here) "On this phone" else "Not on this phone yet", if (here && settings.speech == key) "In use" else if (here) "Use" else "Get", if (here && settings.speech == key) R.color.dim else R.color.accent_text) {
                settings.speech = key
                if (here) draw() else Ears.fetch(this, key) { said -> if (said == null) draw() else ((line!!.getChildAt(0) as LinearLayout).getChildAt(1) as TextView).text = said }
            }.apply { setPadding(dp(4), dp(8), dp(4), dp(8)) }
            list.addView(line)
        }
    }
    }
    sheet.show(); draw()
}
