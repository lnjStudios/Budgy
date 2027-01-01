package com.lnjstudios.budgy

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.LuminanceSource
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.ReaderException
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import java.io.IOException
import kotlin.concurrent.thread

/** Reads the QR in Budgy's Prefs, with the camera or out of a picture. Everything is read on the phone. A picture comes through
 *  Android's own picker, which hands over only the one picked, so no permission for photos or files is needed. */
class ScanActivity : Screen() {
    private lateinit var said: TextView
    private lateinit var tick: ImageView
    private lateinit var title: TextView
    private lateinit var found: LinearLayout     // covers the camera once one was read: a tick, and what is happening
    private lateinit var other: TextView         // the button: a picture instead, or scan again
    private lateinit var eye: Eye
    private val steps by lazy { Steps(this) {} }
    @Volatile private var busy = false      // one was read: connecting

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        said = text(POINT, 17f, R.color.dim).apply { gravity = Gravity.CENTER; setPadding(0, dp(24), 0, dp(4)) }
        eye = Eye(this, still = false, trouble = { said.text = it }) { image ->
            if (!busy) {
                val plane = image.planes[0]
                val grey = ByteArray(plane.buffer.remaining()).also(plane.buffer::get)
                // The last line may come short of a full stride.
                val lines = if (grey.size >= plane.rowStride * image.height) image.height else grey.size / plane.rowStride
                decode(PlanarYUVLuminanceSource(grey, plane.rowStride, lines, 0, 0, image.width, lines, false))?.let(::read)
            }
        }
        tick = ImageView(this).apply { scaleType = ImageView.ScaleType.FIT_CENTER; setColorFilter(getColor(R.color.on_accent)); setPadding(dp(22), dp(22), dp(22), dp(22)) }
        title = text("", 24f, weight = 600).apply { gravity = Gravity.CENTER; setPadding(dp(20), dp(20), dp(20), 0) }
        found = column().apply { gravity = Gravity.CENTER; background = round(R.color.well, 22); isClickable = true; visibility = View.GONE; addView(tick, LinearLayout.LayoutParams(dp(88), dp(88))); addView(title) }
        other = button("Choose from gallery", main = false) { if (found.visibility == View.VISIBLE) again() else pick() }
        page().apply {
            addView(head("Scan Budgy's QR"))
            addView(FrameLayout(context).apply {
                background = round(R.color.well, 22); clipToOutline = true
                addView(eye.look, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
                addView(found, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
            }, LinearLayout.LayoutParams(MATCH_PARENT, eyeHeight()).apply { topMargin = dp(20) })
            addView(said)
            addView(other)
        }
        if (state == null) { if (intent.getBooleanExtra(PICTURE, false)) pick() else if (!eye.allowed()) requestPermissions(arrayOf(Manifest.permission.CAMERA), 1) }
    }

    override fun onResume() { super.onResume(); eye.start() }
    override fun onPause() { eye.stop(); super.onPause() }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<String>, results: IntArray) { if (eye.allowed()) eye.start() else said.text = "Without the camera you can still choose a picture of the QR." }

    /** One was read, by either way. Not on the main thread. */
    private fun read(words: String) {
        if (busy) return
        if (FormPage.clean(words) == null) return runOnUiThread { said.text = "That QR is not Budgy's. It is in Prefs > Automation > Automate Phone > Sync to phone." }
        busy = true
        runOnUiThread {
            // Felt, and the camera goes off: no need to keep pointing.
            buzz()
            eye.wanted = false; eye.stop()
            cover(true, "Found your form", "Copying it to this phone…")
            other.visibility = View.INVISIBLE
            steps.connect(words, aloud = false) { wrong ->
                if (wrong == null) { cover(true, "Your form is ready", ""); said.postDelayed(::finish, 1_000) }
                else { cover(false, "Not copied", wrong); other.text = "Scan again"; other.visibility = View.VISIBLE }
            }
        }
    }

    private fun cover(good: Boolean, what: String, more: String) {
        tick.setImageResource(if (good) R.drawable.ic_check else R.drawable.ic_close); tick.background = round(if (good) R.color.accent else R.color.spend, 44)
        title.text = what; said.text = more
        if (found.visibility != View.VISIBLE) { found.visibility = View.VISIBLE; tick.scaleX = .4f; tick.scaleY = .4f; tick.animate().scaleX(1f).scaleY(1f).setDuration(220).start() }
    }

    private fun again() { busy = false; found.visibility = View.GONE; said.text = POINT; other.text = "Choose from gallery"; eye.wanted = true; eye.start() }

    // ---------- a picture ----------

    private fun pick() { if (!pickPicture()) said.text = "This phone has no picture picker." }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(code: Int, result: Int, data: Intent?) {
        val picture = data?.data?.takeIf { result == Activity.RESULT_OK } ?: return
        said.text = "Looking for the QR…"
        thread {
            val words = try { inPicture(picture) } catch (e: IOException) { null } catch (e: SecurityException) { null }
            if (words != null) read(words) else runOnUiThread { said.text = "No QR found in that picture. Try one where it is larger or sharper." }
        }
    }

    private fun inPicture(picture: Uri): String? {
        fun open(o: BitmapFactory.Options) = contentResolver.openInputStream(picture)?.use { BitmapFactory.decodeStream(it, null, o) }
        val size = BitmapFactory.Options().apply { inJustDecodeBounds = true }.also(::open)
        // A large photo is read small first: quicker, and less grain.
        for (most in intArrayOf(1200, 2800)) {
            val b = open(BitmapFactory.Options().apply { inSampleSize = 1; while (maxOf(size.outWidth, size.outHeight) / inSampleSize > most) inSampleSize *= 2 }) ?: return null
            val dots = IntArray(b.width * b.height).also { b.getPixels(it, 0, b.width, 0, 0, b.width, b.height) }
            decode(RGBLuminanceSource(b.width, b.height, dots))?.let { return it }
        }
        return null
    }

    companion object {
        private const val PICTURE = "picture"
        private const val POINT = "Point at the QR on the server:\nPrefs > Automation > Automate Phone > Sync to phone"
        fun intent(screen: Activity, picture: Boolean) = Intent(screen, ScanActivity::class.java).putExtra(PICTURE, picture)

        /** The words in the QR, dark on light or light on dark; null when there is none. */
        fun decode(seen: LuminanceSource): String? = listOf(seen, seen.invert()).firstNotNullOfOrNull {
            try { QRCodeReader().decode(BinaryBitmap(HybridBinarizer(it)), mapOf(DecodeHintType.TRY_HARDER to true)).text } catch (e: ReaderException) { null }
        }
    }
}
