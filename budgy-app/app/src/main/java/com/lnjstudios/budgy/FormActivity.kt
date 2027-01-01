package com.lnjstudios.budgy

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.HapticFeedbackConstants
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.Toast
import org.json.JSONObject

/** Budgy's form, full screen, with the bank's alert filled in: what a notification opens. `MainActivity` is the same, as the app's front page. */
open class FormActivity : Screen() {
    protected var web: WebView? = null
    private var filled = ""
    private var touched = false
    private val mic by lazy { Mic(this) }
    private val notice get() = intent.getIntExtra(NOTICE, 0)

    override fun onCreate(state: Bundle?) { super.onCreate(state); if (FormPage(this).ready) show() else noForm() }

    /** Nothing fetched from Budgy yet: the front page says what to do. */
    protected open fun noForm() { startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); finish() }

    /** Saved, and said so. */
    protected open fun done() = finishAndRemoveTask()

    @SuppressLint("SetJavaScriptEnabled", "JavascriptInterface")
    protected fun show() {
        web = WebView(this).apply {
            setBackgroundColor(getColor(R.color.background))
            overScrollMode = View.OVER_SCROLL_NEVER
            settings.javaScriptEnabled = true
            settings.textZoom = 100   // the page fits itself to the screen
            addJavascriptInterface(Bridge(), "BudgyApp")
            webViewClient = object : WebViewClient() {
                // The page can save entries, so nothing else may load into it: only its font comes from outside.
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true
                override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? =
                    if (request.url.scheme == "data" || request.url.host in FONTS) null
                    else WebResourceResponse("text/plain", "utf-8", 403, "No", emptyMap(), "".byteInputStream())
            }
        }
        setContentView(FrameLayout(this).apply { addView(web); keepOffBars(this) })
        fill(alert())
    }

    override fun onResume() {
        super.onResume()
        // An SMS may have come since "Used Google Pay" was tapped: take in its text, unless something was already typed.
        if (web != null && !touched && alert() != filled) fill(alert())
    }

    /** Leaving stops a recording, and keeps it. */
    override fun onPause() { letGo(about); super.onPause() }

    override fun onDestroy() {
        web?.let { (it.parent as? ViewGroup)?.removeView(it); it.destroy() }
        Ears.rest()
        super.onDestroy()
    }

    override fun onUserInteraction() { touched = true }

    private fun alert() = Notices.alert(this, notice) ?: intent.getStringExtra(ALERT).orEmpty()

    protected open fun fill(alert: String) {
        filled = alert
        web?.loadDataWithBaseURL("https://form.budgy.invalid/", FormPage(this).html(alert, !dark), "text/html", "utf-8", null)
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(code: Int, result: Int, data: Intent?) { if (result == RESULT_OK) done() }

    // ---------- held to speak ----------

    private var about = ""

    private fun hold() {
        when {
            Build.VERSION.SDK_INT < 29 -> Toast.makeText(this, "Voice notes need Android 10 or later", Toast.LENGTH_LONG).show()
            checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED -> requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1)
            !mic.start() -> Toast.makeText(this, Mic.BUSY, Toast.LENGTH_LONG).show()
            else -> { web?.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS); window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) }
        }
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<String>, results: IntArray) = Toast.makeText(this,
        if (results.firstOrNull() == PackageManager.PERMISSION_GRANTED) "Now hold the button and speak" else "Budgy may not use the microphone. It can be allowed in App info > Permissions.", Toast.LENGTH_LONG).show()

    private fun letGo(about: String) {
        if (!mic.on) return
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val seconds = mic.stop() ?: return Toast.makeText(this, "Hold it while you speak", Toast.LENGTH_SHORT).show()
        heard(mic.file, seconds, alert(), about) { saved -> if (saved) { answered(); done() } }
    }

    /** The notification asked; this was the answer. */
    private fun answered() { if (notice != 0) Notices.done(this, notice) }

    /** What the page calls (budgy/phone_form.html), on a thread of its own. `about`: what is filled in so far, in the message's own lines. */
    inner class Bridge {
        @JavascriptInterface
        fun save(body: String, detail: String, chat: String): Boolean = try {
            Store.of(this@FormActivity).add(body, detail, chat)
            Sender.start(this@FormActivity)
            runOnUiThread { touched = true; answered() }
            true
        } catch (e: android.database.SQLException) { false }

        @JavascriptInterface
        fun close() = runOnUiThread { done() }

        /** A photo of the bill instead. The form waits behind, and is done once that is saved. */
        @JavascriptInterface
        fun note(kind: String, about: String) = runOnUiThread { startActivityForResult(BillActivity.intent(this@FormActivity, notice, about), 1) }

        /** The form up to app 0.9 had buttons for both. */
        @JavascriptInterface
        fun note(kind: String) = if (kind == "bill") note(kind, "") else runOnUiThread { startActivityForResult(VoiceActivity.intent(this@FormActivity, notice), 1) }

        @JavascriptInterface
        fun talk(on: Boolean, about: String) = runOnUiThread { if (on) { this@FormActivity.about = about; hold() } else letGo(about) }

        /** 0 to 100, under 0 when it is not recording. */
        @JavascriptInterface
        fun loud(): Int { if (mic.seconds >= Mic.LONGEST) return -1; return mic.loud()?.let { (it * 100).toInt() } ?: -1 }

        /** Spent today, and what today may still take by what the laptop last said. `look`: something in Settings needs doing. */
        @JavascriptInterface
        fun figures(): String {
            val app = applicationContext
            val now = System.currentTimeMillis()
            val last = Figures.last(app)
            val n = Figures.now(last, Store.of(app).since(now - 31L * 24 * 3600 * 1000), now, FormPage(app).limit(last))
            return JSONObject().put("spent", inr(n.spentToday)).put("left", n.dayLeft?.let { inr(Math.abs(it)) }).put("over", (n.dayLeft ?: 0) < 0)
                .put("look", Update.ready(app) != null || Steps(this@FormActivity) {}.all().any { !it.done && !it.extra }).toString()
        }

        @JavascriptInterface
        fun open(what: String) = runOnUiThread { startActivity(Intent(this@FormActivity, if (what == "settings") SettingsActivity::class.java else TodayActivity::class.java)) }
    }

    companion object {
        private const val ALERT = "alert"
        private const val NOTICE = "notice"
        private val FONTS = setOf("fonts.googleapis.com", "fonts.gstatic.com")

        fun intent(context: Context, alert: String = "", notice: Int = 0) = Intent(context, FormActivity::class.java)
            .setData(Uri.parse("budgy:form/$notice/${alert.hashCode()}"))   // extras alone do not tell two alerts apart
            .putExtra(ALERT, alert).putExtra(NOTICE, notice)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    }
}
