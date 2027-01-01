package com.lnjstudios.budgy

import android.Manifest
import android.annotation.SuppressLint
import android.content.pm.PackageManager
import android.graphics.ImageFormat
import android.graphics.Matrix
import android.graphics.SurfaceTexture
import android.hardware.camera2.CameraAccessException
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.media.Image
import android.media.ImageReader
import android.os.Handler
import android.os.HandlerThread
import android.util.Size
import android.view.Surface
import android.view.TextureView

/** The back camera, shown in `look` (upright 4:3). `still` false: `seen` gets every frame, in grey (the QR). `still` true: only a
 *  full JPEG for each `shoot`. `seen` is never on the main thread; `trouble` always is. */
class Eye(private val screen: Screen, private val still: Boolean, private val trouble: (String) -> Unit, private val seen: (Image) -> Unit) {
    val look = TextureView(screen).apply { contentDescription = "Camera" }
    var wanted = true                       // false: stays off when the screen comes back
    var light = false; private set
    var hasLight = false; private set
    private var turned = 90
    private var frames: HandlerThread? = null
    private var camera: CameraDevice? = null
    private var session: CameraCaptureSession? = null
    private var reader: ImageReader? = null
    private var shown: Surface? = null
    private var on: Handler? = null

    init {
        look.surfaceTextureListener = object : TextureView.SurfaceTextureListener {
            override fun onSurfaceTextureAvailable(s: SurfaceTexture, w: Int, h: Int) { fit(); start() }
            override fun onSurfaceTextureSizeChanged(s: SurfaceTexture, w: Int, h: Int) = fit()
            override fun onSurfaceTextureDestroyed(s: SurfaceTexture): Boolean { stop(); return true }
            override fun onSurfaceTextureUpdated(s: SurfaceTexture) = Unit
        }
    }

    val running get() = session != null

    fun allowed() = screen.checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

    /** Fills the box with the upright picture, cutting what is over instead of squeezing it. */
    private fun fit() {
        val w = look.width.toFloat(); val h = look.height.toFloat()
        if (w == 0f || h == 0f) return
        val scale = maxOf(w / 3, h / 4)
        look.setTransform(Matrix().apply { setScale(3 * scale / w, 4 * scale / h, w / 2, h / 2) })
    }

    @SuppressLint("MissingPermission")
    fun start() {
        if (!wanted || frames != null || !look.isAvailable || !allowed()) return
        val manager = screen.getSystemService(CameraManager::class.java)
        try {
            val id = manager.cameraIdList.firstOrNull { manager.getCameraCharacteristics(it).get(CameraCharacteristics.LENS_FACING) == CameraCharacteristics.LENS_FACING_BACK }
                ?: manager.cameraIdList.firstOrNull() ?: return trouble("This phone has no camera.")
            val about = manager.getCameraCharacteristics(id)
            hasLight = about.get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
            turned = about.get(CameraCharacteristics.SENSOR_ORIENTATION) ?: 90
            val map = about.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)!!
            fun best(format: Int, most: Int) = map.getOutputSizes(format).filter { it.width * 3 == it.height * 4 && it.width <= most }.maxByOrNull { it.width } ?: Size(640, 480)
            val view = best(ImageFormat.YUV_420_888, 1600)
            val picture = if (still) best(ImageFormat.JPEG, 4200) else view
            val on = Handler(HandlerThread("camera").also { it.start(); frames = it }.looper).also { this.on = it }
            manager.openCamera(id, object : CameraDevice.StateCallback() {
                override fun onOpened(c: CameraDevice) { if (frames == null) c.close() else { camera = c; watch(c, view, picture, on) } }
                override fun onDisconnected(c: CameraDevice) = c.close()
                override fun onError(c: CameraDevice, error: Int) { c.close(); screen.runOnUiThread { trouble(BUSY) } }
            }, on)
        } catch (e: CameraAccessException) { stop(); trouble(BUSY) }
    }

    @Suppress("DEPRECATION")
    private fun watch(c: CameraDevice, view: Size, picture: Size, on: Handler) {
        val shown = Surface((look.surfaceTexture ?: return).apply { setDefaultBufferSize(view.width, view.height) }).also { shown = it }
        val images = ImageReader.newInstance(picture.width, picture.height, if (still) ImageFormat.JPEG else ImageFormat.YUV_420_888, 2).also { reader = it }
        images.setOnImageAvailableListener({ r -> r.acquireLatestImage()?.use(seen) }, on)
        try {
            c.createCaptureSession(listOf(shown, images.surface), object : CameraCaptureSession.StateCallback() {
                override fun onConfigured(s: CameraCaptureSession) { session = s; run() }
                override fun onConfigureFailed(s: CameraCaptureSession) = screen.runOnUiThread { trouble("Couldn't start the camera.") }
            }, on)
        } catch (e: CameraAccessException) { /* closed meanwhile */ } catch (e: IllegalStateException) { }
    }

    private fun request(kind: Int, vararg to: Surface?) = camera!!.createCaptureRequest(kind).apply {
        to.forEach { addTarget(it!!) }
        set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE)
        if (light) set(CaptureRequest.FLASH_MODE, CaptureRequest.FLASH_MODE_TORCH)
    }

    private fun run() = safely {
        session!!.setRepeatingRequest((if (still) request(CameraDevice.TEMPLATE_PREVIEW, shown) else request(CameraDevice.TEMPLATE_PREVIEW, shown, reader!!.surface)).build(), null, on)
    }

    fun light(on: Boolean) { light = on; if (session != null) run() }

    /** Takes one picture. False when the camera is not on yet. */
    fun shoot(): Boolean = session != null && safely {
        session!!.capture(request(CameraDevice.TEMPLATE_STILL_CAPTURE, reader!!.surface).apply { set(CaptureRequest.JPEG_ORIENTATION, turned); set(CaptureRequest.JPEG_QUALITY, 95) }.build(), null, on)
    }

    private fun safely(what: () -> Unit) = try { what(); true } catch (e: CameraAccessException) { false } catch (e: IllegalStateException) { false } catch (e: NullPointerException) { false /* closed meanwhile */ }

    fun stop() {
        session = null
        camera?.close(); camera = null
        frames?.quitSafely(); frames = null; on = null
        reader?.close(); reader = null
    }

    private companion object { const val BUSY = "The camera is in use by another app. Try again, or choose from gallery." }
}
