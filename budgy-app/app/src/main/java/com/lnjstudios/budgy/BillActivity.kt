package com.lnjstudios.budgy

import android.Manifest
import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.media.ExifInterface
import android.net.Uri
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import java.io.File
import java.io.IOException
import kotlin.concurrent.thread

/** A photo of a bill, or one from the gallery or a PDF, for the laptop to read. */
class BillActivity : Screen() {
    private lateinit var body: LinearLayout
    private lateinit var foot: LinearLayout
    private var said: TextView? = null
    private var eye: Eye? = null
    private var file: File? = null
    private val notice get() = intent.getIntExtra(VoiceActivity.NOTICE, 0)
    private val about get() = intent.getStringExtra(ABOUT).orEmpty()
    private val alert get() = Notices.alert(this, notice).orEmpty()

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        foot = column().apply { setPadding(dp(20), 0, dp(20), dp(16)) }
        page(foot).apply { addView(head("Scan bill")); body = column(); addView(body) }
        if (FormPage(this).whose() == null) { body.addView(text("Connect to Budgy in Settings first.", 17f, R.color.dim).apply { setPadding(dp(4), dp(24), dp(4), 0) }); return }
        point()
        if (state == null && !eye!!.allowed()) requestPermissions(arrayOf(Manifest.permission.CAMERA), 1)
    }

    override fun onResume() { super.onResume(); eye?.start() }
    override fun onPause() { eye?.stop(); super.onPause() }
    override fun onDestroy() { if (isFinishing) file?.delete(); super.onDestroy() }
    override fun onRequestPermissionsResult(code: Int, permissions: Array<String>, results: IntArray) { if (eye?.allowed() == true) eye?.start() else said?.text = "Camera not allowed. You can still choose a photo or a PDF." }

    // ---------- the camera ----------

    private fun point() {
        file?.delete(); file = null
        body.removeAllViews(); foot.removeAllViews()
        val said = text("Fit the whole bill in the frame", 16f, R.color.dim).apply { gravity = Gravity.CENTER; setPadding(0, dp(18), 0, 0) }.also { said = it }
        val eye = Eye(this, still = true, trouble = { said.text = it }) { image ->
            val jpeg = image.planes[0].buffer.let { b -> ByteArray(b.remaining()).also(b::get) }
            runOnUiThread { eye?.stop(); eye = null; keep { picture(camera = true) { jpeg.inputStream() } } }
        }.also { eye = it }
        val outline = Outline(this)
        body.addView(FrameLayout(this).apply {
            background = round(R.color.well, 22); clipToOutline = true
            addView(eye.look, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
            addView(outline, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
            addView(over(R.drawable.ic_light, "Flash") { b -> if (eye.hasLight) { eye.light(!eye.light); b.isSelected = eye.light; b.background = round(if (eye.light) R.color.brand else R.color.over, 24) } else said.text = "This camera has no flash." }, corner(Gravity.END))
        }, LinearLayout.LayoutParams(MATCH_PARENT, eyeHeight()).apply { topMargin = dp(20) })
        body.addView(said)
        foot.addView(LinearLayout(this).apply {
            clipChildren = false; gravity = Gravity.CENTER
            fun add(image: Int, says: String, tap: () -> Unit) = addView(icon(image, says, tap), LinearLayout.LayoutParams(dp(56), dp(56)))
            add(R.drawable.ic_image, "Choose from gallery") { if (!pickPicture()) said.text = "No gallery app found." }
            // The shutter, as every camera has it.
            addView(FrameLayout(context).apply {
                background = raised(38); contentDescription = "Take photo"
                addView(View(context).apply { background = round(R.color.accent, 29) }, FrameLayout.LayoutParams(dp(58), dp(58), Gravity.CENTER))
                press(38) { if (!eye.shoot()) said.text = if (eye.allowed()) "The camera is starting…" else "Camera not allowed. Allow it in App info > Permissions." else buzz() }
            }, LinearLayout.LayoutParams(dp(76), dp(76)).apply { marginStart = dp(40); marginEnd = dp(40); topMargin = dp(8); bottomMargin = dp(8) })
            add(R.drawable.ic_file, "Choose a PDF") { try { startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("application/pdf"), 2) } catch (e: ActivityNotFoundException) { said.text = "No file picker found." } }
        })
        follow(eye, outline)
    }

    /** Draws a line around the bill as the camera sees it, a few times a second. */
    private fun follow(of: Eye, outline: Outline) {
        if (eye !== of || isDestroyed) return
        val small = if (of.running) of.look.getBitmap(120, 160) else null
        if (small == null) { outline.show(null); outline.postDelayed({ follow(of, outline) }, 300); return }
        thread {
            val quad = Crop.find(small)
            small.recycle()
            runOnUiThread {
                outline.show(quad?.let { q -> FloatArray(8) { q[it] * if (it % 2 == 0) outline.width else outline.height }.also(of.look.getTransform(null)::mapPoints) })
                outline.postDelayed({ follow(of, outline) }, 200)
            }
        }
    }

    /** A button on top of a picture. */
    private fun over(image: Int, says: String, tap: (ImageView) -> Unit) = ImageView(this).apply {
        setImageResource(image); contentDescription = says; scaleType = ImageView.ScaleType.CENTER; background = round(R.color.over, 24)
        press(24) { tap(this) }
    }
    private fun corner(side: Int) = FrameLayout.LayoutParams(dp(48), dp(48), Gravity.TOP or side).apply { setMargins(dp(14), dp(14), dp(14), 0) }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(code: Int, result: Int, data: Intent?) {
        val picked = data?.data?.takeIf { result == Activity.RESULT_OK } ?: return
        eye?.stop(); eye = null
        keep {
            if (code == 2) File(cacheDir, "bill.pdf").also { to -> (contentResolver.openInputStream(picked) ?: throw IOException()).use { i -> to.outputStream().use(i::copyTo) } }
            else picture(camera = false) { contentResolver.openInputStream(picked) ?: throw IOException() }
        }
    }

    private var cut = false     // the picture is a photo, so its bill may be cut out unasked; a screenshot stays whole

    /** Upright, and no larger than a model needs to read small print. Not on the main thread. */
    private fun picture(camera: Boolean, open: () -> java.io.InputStream): File {
        val size = BitmapFactory.Options().apply { inJustDecodeBounds = true }.also { o -> open().use { BitmapFactory.decodeStream(it, null, o) } }
        if (size.outWidth <= 0) throw IOException()
        cut = camera || open().use { ExifInterface(it).getAttribute(ExifInterface.TAG_MAKE) != null }
        val turn = open().use { when (ExifInterface(it).getAttributeInt(ExifInterface.TAG_ORIENTATION, 1)) { 6 -> 90f; 3 -> 180f; 8 -> 270f; else -> 0f } }
        val most = maxOf(size.outWidth, size.outHeight)
        val b = open().use { BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply { inSampleSize = 1; while (most / (inSampleSize * 2) >= LARGEST) inSampleSize *= 2 }) } ?: throw IOException()
        val scale = minOf(1f, LARGEST.toFloat() / maxOf(b.width, b.height))
        val upright = Bitmap.createBitmap(b, 0, 0, b.width, b.height, Matrix().apply { postScale(scale, scale); postRotate(turn) }, true)
        return File(cacheDir, "bill.jpg").also { to -> to.outputStream().use { upright.compress(Bitmap.CompressFormat.JPEG, 85, it) } }
    }

    private fun keep(make: () -> File) {
        body.removeAllViews(); foot.removeAllViews()
        body.addView(text("Loading…", 17f, R.color.dim).apply { setPadding(dp(4), dp(24), dp(4), 0) })
        thread {
            val made = try { make() } catch (e: IOException) { null } catch (e: SecurityException) { null }
            val shown = made?.takeIf { it.extension == "jpg" }?.let { BitmapFactory.decodeFile(it.path, BitmapFactory.Options().apply { inSampleSize = 2 }) }
            val quad = if (cut) shown?.let(Crop::find) else null
            runOnUiThread { if (!isDestroyed) { file = made; if (made != null) check(made, shown, quad) else { point(); eye?.start(); said?.text = "Couldn't open this file." } } }
        }
    }

    // ---------- before it goes ----------

    private fun check(made: File, shown: Bitmap?, quad: FloatArray?) {
        body.removeAllViews(); foot.removeAllViews()
        val paper = shown?.let { Paper(this, it, quad).apply { contentDescription = "Bill" } }
        val amount = amountBox(Notes.line(about, "Amount") ?: Alerts.amount(alert).orEmpty())
        val words = box("Note, like “split with Asha”", Notes.line(about, "Note").orEmpty(), InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES)
        val wrong = text("", 15f, R.color.spend_text, 500).apply { visibility = View.GONE; setPadding(dp(4), dp(10), 0, 0) }
        if (shown == null) body.addView(card(row("PDF", "${made.length() / 1024} KB"), top = 20))
        else body.addView(FrameLayout(this).apply {
            background = round(R.color.well, 22); clipToOutline = true
            addView(paper, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
            lateinit var whole: TextView
            val crop = over(R.drawable.ic_crop, "Crop") { b -> paper!!.adjusting = !paper.adjusting; b.setImageResource(if (paper.adjusting) R.drawable.ic_check else R.drawable.ic_crop); b.contentDescription = if (paper.adjusting) "Done" else "Crop"; whole.visibility = if (paper.adjusting) View.VISIBLE else View.GONE }
            whole = text("Reset", 15f, R.color.on_over, 500).apply { gravity = Gravity.CENTER; setPadding(dp(16), 0, dp(16), 0); background = round(R.color.over, 24); visibility = View.GONE; press(24) { paper!!.whole(); crop.setImageResource(R.drawable.ic_crop); crop.contentDescription = "Crop"; visibility = View.GONE } }
            addView(crop, corner(Gravity.END)); addView(whole, corner(Gravity.START).apply { width = WRAP_CONTENT })
        },
            LinearLayout.LayoutParams(MATCH_PARENT, resources.displayMetrics.heightPixels * 2 / 5).apply { topMargin = dp(20) })
        body.addView(heading("Amount")); body.addView(amount)
        body.addView(text("Optional. The server reads it from the bill.", 14f, R.color.dim).apply { setPadding(dp(4), dp(10), dp(4), dp(6)) })
        body.addView(words); body.addView(wrong)
        Notes.rest(about).takeIf { it.isNotEmpty() }?.let { more -> body.addView(text("Details: " + more.lines().joinToString(" · ") { it.substringAfter(": ") }, 15f, R.color.dim).apply { setPadding(dp(4), dp(12), dp(4), 0) }) }
        foot.addView(pair(button("Retake", main = false) { point(); eye?.start() }, button("Save") {
            val typed = amount.text.toString()
            val total = Notes.amount(typed)
            if (typed.isNotBlank() && total == null) { wrong.text = "Enter a valid amount"; wrong.visibility = View.VISIBLE }
            else try { paper?.quad?.let { cutOut(made, it) }; Notes.save(this, made, Notes.BILL, if (made.extension == "pdf") "application/pdf" else "image/jpeg", total, words.text.toString().trim(), alert, Notes.rest(about)); file = null; saved(notice) }
            catch (e: IOException) { wrong.text = e.message; wrong.visibility = View.VISIBLE }
        }))
    }

    /** Only the bill, laid flat, in place of the whole photo. */
    private fun cutOut(photo: File, quad: FloatArray) {
        val flat = Crop.flat(BitmapFactory.decodeFile(photo.path) ?: return, quad)
        photo.outputStream().use { flat.compress(Bitmap.CompressFormat.JPEG, 85, it) }
    }

    companion object {
        private const val LARGEST = 2400
        private const val ABOUT = "about"
        /** `about`: what the form was already filled with. */
        fun intent(context: Context, notice: Int = 0, about: String = "") = Intent(context, BillActivity::class.java).setData(Uri.parse("budgy:bill/$notice")).putExtra(VoiceActivity.NOTICE, notice).putExtra(ABOUT, about)
    }
}
