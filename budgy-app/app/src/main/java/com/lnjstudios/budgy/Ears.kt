package com.lnjstudios.budgy

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.media.AudioFormat
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.speech.ModelDownloadListener
import android.speech.RecognitionListener
import android.speech.RecognitionSupport
import android.speech.RecognitionSupportCallback
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import java.io.File
import java.io.IOException
import kotlin.concurrent.thread

/** Reads a recording with the speech model Android itself keeps on the phone (Android 13+), so a voice note can stand in today's figure
 *  at once. No model of ours to carry; each language is a download by Android, once. Everything here is for the main thread. */
@android.annotation.TargetApi(33)
object Ears {
    val LANGUAGES = listOf("en-IN" to "English", "hi-IN" to "Hindi", "bn-IN" to "Bengali")
    private const val PATIENCE = 20_000L

    /** Google's own service, for phones that have it but do not name it as their on-device one. */
    private fun google(context: Context) = context.packageManager.queryIntentServices(Intent("android.speech.RecognitionService"), 0)
        .firstOrNull { it.serviceInfo.packageName == "com.google.android.tts" }?.serviceInfo?.let { ComponentName(it.packageName, it.name) }

    fun there(context: Context) = Build.VERSION.SDK_INT >= 33 && (SpeechRecognizer.isOnDeviceRecognitionAvailable(context) || google(context) != null)

    /** One for everything asked, until `rest`: closing one just as another starts cuts that one off too. */
    private var one: SpeechRecognizer? = null
    private fun recognizer(context: Context) = one ?: (if (SpeechRecognizer.isOnDeviceRecognitionAvailable(context)) SpeechRecognizer.createOnDeviceSpeechRecognizer(context.applicationContext)
        else SpeechRecognizer.createSpeechRecognizer(context.applicationContext, google(context))).also { one = it }
    fun rest() { one?.destroy(); one = null }

    private fun ask(language: String) = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
        .putExtra(RecognizerIntent.EXTRA_LANGUAGE, language).putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)

    /** The languages on the phone, and those it could fetch; both empty when it will not say. */
    fun languages(context: Context, back: (on: Set<String>, can: Set<String>) -> Unit) {
        if (!there(context)) return back(emptySet(), emptySet())
        val r = recognizer(context)
        val once = Once { on: Set<String>, can: Set<String> -> back(on, can) }
        r.checkRecognitionSupport(ask("en-IN"), context.mainExecutor, object : RecognitionSupportCallback {
            override fun onSupportResult(s: RecognitionSupport) = once(s.installedOnDeviceLanguages.toSet(), (s.supportedOnDeviceLanguages + s.pendingOnDeviceLanguages).toSet())
            override fun onError(error: Int) = once(emptySet(), emptySet())
        })
        Handler(Looper.getMainLooper()).postDelayed({ once(emptySet(), emptySet()) }, 5_000)
    }

    /** Has Android fetch a language. `said`: how it goes, then null once it is here. */
    fun fetch(context: Context, language: String, said: (String?) -> Unit) {
        val r = recognizer(context)
        if (Build.VERSION.SDK_INT < 34) { r.triggerModelDownload(ask(language)); said("Android is fetching it"); return }
        r.triggerModelDownload(ask(language), context.mainExecutor, object : ModelDownloadListener {
            override fun onProgress(percent: Int) = said("Fetching, $percent%")
            override fun onSuccess() = said(null)
            override fun onScheduled() = said("Android will fetch it when it can")
            override fun onError(error: Int) = said("Not fetched. Tap to try again")
        })
    }

    /** What is said in `file`, or null when it could not be read. */
    fun hear(context: Context, file: File, language: String, back: (String?) -> Unit) {
        val r = recognizer(context)
        val heard = StringBuilder()
        val (out, into) = ParcelFileDescriptor.createPipe()
        val once = Once { words: String?, _: Unit -> r.cancel(); try { out.close() } catch (e: IOException) { }; back(words?.trim()?.ifEmpty { null }) }
        fun take(b: Bundle?) { b?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.let { heard.append(it).append(' ') } }
        r.setRecognitionListener(object : RecognitionListener {
            override fun onResults(b: Bundle?) { take(b); once(heard.toString(), Unit) }
            override fun onSegmentResults(b: Bundle) = take(b)
            override fun onEndOfSegmentedSession() = once(heard.toString(), Unit)
            override fun onError(error: Int) { android.util.Log.i("Budgy", "speech: error $error"); once(heard.toString(), Unit) }
            override fun onReadyForSpeech(b: Bundle?) = Unit
            override fun onBeginningOfSpeech() = Unit
            override fun onRmsChanged(db: Float) = Unit
            override fun onBufferReceived(b: ByteArray?) = Unit
            override fun onEndOfSpeech() = Unit
            override fun onPartialResults(b: Bundle?) = Unit
            override fun onEvent(type: Int, b: Bundle?) = Unit
        })
        r.startListening(ask(language).putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE, out)
            .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_CHANNEL_COUNT, 1).putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_ENCODING, AudioFormat.ENCODING_PCM_16BIT)
            .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_SAMPLING_RATE, RATE)
            // To the end of the recording, not to the first pause in it.
            .putExtra(RecognizerIntent.EXTRA_SEGMENTED_SESSION, RecognizerIntent.EXTRA_AUDIO_SOURCE))
        thread { try { ParcelFileDescriptor.AutoCloseOutputStream(into).use { it.write(plain(file)); it.write(ByteArray(RATE)) } } catch (e: IOException) { /* it stopped listening */ } catch (e: IllegalStateException) { } }
        Handler(Looper.getMainLooper()).postDelayed({ once(heard.toString(), Unit) }, PATIENCE)
    }

    private class Once<A, B>(private val what: (A, B) -> Unit) { private var done = false; operator fun invoke(a: A, b: B) { if (!done) { done = true; what(a, b) } } }

    private const val RATE = 16_000

    /** The recording as the recognizer takes it: 16 kHz, one channel, 16 bits. Opus always opens at 48 kHz. */
    fun plain(file: File): ByteArray {
        val from = MediaExtractor().apply { setDataSource(file.path); selectTrack(0) }
        val format = from.getTrackFormat(0)
        val codec = MediaCodec.createDecoderByType(format.getString(MediaFormat.KEY_MIME)!!)
        val all = java.io.ByteArrayOutputStream()
        try {
            codec.configure(format, null, null, 0); codec.start()
            var rate = format.getInteger(MediaFormat.KEY_SAMPLE_RATE); var channels = 1
            val info = MediaCodec.BufferInfo()
            var fed = false
            while (true) {
                if (!fed) codec.dequeueInputBuffer(10_000).takeIf { it >= 0 }?.let { i ->
                    val n = from.readSampleData(codec.getInputBuffer(i)!!, 0)
                    fed = n < 0
                    codec.queueInputBuffer(i, 0, maxOf(n, 0), maxOf(from.sampleTime, 0), if (fed) MediaCodec.BUFFER_FLAG_END_OF_STREAM else 0)
                    from.advance()
                }
                val o = codec.dequeueOutputBuffer(info, 10_000)
                if (o == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) { rate = codec.outputFormat.getInteger(MediaFormat.KEY_SAMPLE_RATE); channels = codec.outputFormat.getInteger(MediaFormat.KEY_CHANNEL_COUNT) }
                if (o < 0) continue
                val sound = ShortArray(info.size / 2).also { codec.getOutputBuffer(o)!!.order(java.nio.ByteOrder.nativeOrder()).asShortBuffer().get(it) }
                codec.releaseOutputBuffer(o, false)
                // Several samples into one: the mean of each run.
                val run = maxOf(1, rate / RATE) * channels
                for (i in 0..sound.size - run step run) { var sum = 0; for (j in i until i + run) sum += sound[j]; val v = sum / run; all.write(v and 0xFF); all.write(v shr 8 and 0xFF) }
                if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) return all.toByteArray()
            }
        } finally { codec.release(); from.release() }
    }
}
