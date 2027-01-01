package com.lnjstudios.budgy

import android.content.Context
import android.media.MediaRecorder
import android.os.Build
import java.io.File
import java.io.IOException

/** Records a voice note as Telegram has them (OGG Opus, Android 10+). Asked for its loudness from the form's own thread, hence the locks. */
class Mic(private val context: Context) {
    val file by lazy { File(context.cacheDir, "voice.ogg") }
    private var recorder: MediaRecorder? = null
    private var from = 0L

    val on @Synchronized get() = recorder != null
    val seconds @Synchronized get() = if (recorder == null) 0 else (System.currentTimeMillis() - from) / 1000

    /** False when something else has the microphone. */
    @android.annotation.TargetApi(29)
    @Suppress("DEPRECATION")
    @Synchronized fun start(): Boolean {
        if (recorder != null) return true
        file.delete()
        val r = if (Build.VERSION.SDK_INT >= 31) MediaRecorder(context) else MediaRecorder()
        try {
            r.setAudioSource(MediaRecorder.AudioSource.VOICE_RECOGNITION)
            r.setOutputFormat(MediaRecorder.OutputFormat.OGG); r.setAudioEncoder(MediaRecorder.AudioEncoder.OPUS)
            r.setAudioChannels(1); r.setAudioSamplingRate(48_000); r.setAudioEncodingBitRate(32_000)
            r.setOutputFile(file); r.prepare(); r.start()
        } catch (e: IOException) { r.release(); return false } catch (e: RuntimeException) { r.release(); return false }
        recorder = r; from = System.currentTimeMillis()
        return true
    }

    /** 0 to 1, or null when it is not recording. */
    @Synchronized fun loud() = recorder?.let { Math.sqrt(it.maxAmplitude / 32_767.0).toFloat() }

    /** How many seconds it has, or null when that was too short to say anything. */
    @Synchronized fun stop(): Long? {
        val r = recorder ?: return null
        recorder = null
        val lasted = System.currentTimeMillis() - from
        val good = try { r.stop(); true } catch (e: RuntimeException) { false /* stopped before anything was recorded */ }
        r.release()
        return if (good && lasted >= 700) lasted / 1000 else null
    }

    companion object {
        const val LONGEST = 180L
        const val BUSY = "The microphone is not free. Close the app that uses it and try again."
        fun clock(seconds: Long) = "%d:%02d".format(seconds / 60, seconds % 60)
    }
}

/** What the phone made of a recording, sliding up from below: only to check, and for today's figure. The laptop listens to the recording itself.
 *  `about`: what the form was already filled with. `after`: whether it was saved, else it is thrown away. */
fun Screen.heard(file: File, seconds: Long, alert: String, about: String = "", after: (Boolean) -> Unit) {
    var saved = false
    val known = Notes.line(about, "Amount") ?: Alerts.amount(alert)
    val words = text("", 20f, weight = 500).apply { setPadding(dp(4), dp(10), dp(4), dp(2)) }
    val box = amountBox(known.orEmpty())
    val sheet = Sheet(this, "I heard this", "${Mic.clock(seconds)} recorded. The laptop listens to it properly, so a wrong word here is fine.")
    val rest = (listOfNotNull(Notes.line(about, "Note")) + Notes.rest(about).lines().map { it.substringAfter(": ") }).filter { it.isNotBlank() }.joinToString(" · ")
    sheet.fill(words, *listOfNotNull(rest.takeIf { it.isNotEmpty() }?.let { text("With it: $it", 15f, R.color.dim).apply { setPadding(dp(4), dp(8), dp(4), 0) } }).toTypedArray(),
        text("How much", 14f, R.color.dim, 500).apply { setPadding(dp(4), dp(16), 0, 0) }, box)
    var guess: String? = null
    sheet.foot(pair(button("Throw away", main = false) { sheet.dismiss() }, button("Save") {
        val typed = box.text.toString()
        val amount = Notes.amount(typed)
        if (typed.isNotBlank() && amount == null) sheet.wrong("That is not an amount.")
        else try {
            Notes.save(this, file, Notes.VOICE, "audio/ogg", amount, Notes.line(about, "Note").orEmpty(), alert, Notes.rest(about), heard = amount != null && typed == guess)
            saved = true; sheet.dismiss()
        } catch (e: IOException) { sheet.wrong(e.message!!) }
    }))
    sheet.setOnDismissListener { if (!saved) file.delete(); after(saved) }
    sheet.show()
    // The amount typed in the form or from the bank is the right one, and so is one typed meanwhile.
    listen(file, words, { sheet.isShowing && !isDestroyed }) { said -> if (known == null && box.text.isEmpty()) Heard.amount(said)?.let { guess = it; box.setText(it); box.setSelection(it.length) } }
}

/** Shows what the phone's own speech reader hears in a recording, if it has one for the language picked. */
private fun Screen.listen(file: File, shown: android.widget.TextView, still: () -> Boolean, heard: (String) -> Unit) {
    val language = Settings(this).speech
    val none = "The laptop will make it out."
    if (!Ears.there(this)) { shown.text = none; return }
    shown.text = "Listening back…"
    Ears.languages(this) { on, can ->
        if (!still()) return@languages
        if (language !in on) {
            shown.text = if (language in can) "Tap here to let this phone make it out too." else none
            if (language in can) shown.setOnClickListener { speech { if (still()) listen(file, shown, still, heard) } }
            return@languages
        }
        shown.setOnClickListener(null); shown.isClickable = false
        Ears.hear(this, file, language) { words ->
            if (!still()) return@hear
            shown.text = if (words == null) "I could not make it out. The laptop will." else "“$words”"
            words?.let(heard)
        }
    }
}
