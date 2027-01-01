package com.lnjstudios.budgy

import android.content.Context
import android.widget.Toast
import java.io.IOException
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import kotlin.concurrent.thread

/** Hears Budgy's server say it has something new, as it starts or from Sync to phone (budgy/phone.py, `push`). The ring carries nothing but
 *  whether someone pressed the button: the phone fetches with its own saved link, so a stranger on the Wi-Fi could at most make it look once
 *  more. Opened by PaymentListener, which Android keeps running, and by every screen, for a phone without notification access. */
object Bell {
    private const val PORT = 8768   // budgy/phone.py's APP_PORT
    private var open = false
    private var rangAt = 0L

    @Synchronized fun open(context: Context) {
        if (open) return
        open = true
        val app = context.applicationContext
        thread(name = "bell") {
            try {
                ServerSocket().use { door ->
                    door.reuseAddress = true
                    door.bind(InetSocketAddress(PORT))
                    while (true) door.accept().use { answer(app, it) }
                }
            } catch (e: IOException) { /* another Budgy has the port: the hourly look goes on, and the next screen tries again */ } finally { open = false }
        }
    }

    private fun answer(app: Context, who: Socket) = try {
        who.soTimeout = 3_000
        val asked = ByteArray(1_000).let { String(it, 0, maxOf(0, who.getInputStream().read(it)), Charsets.ISO_8859_1) }
        val near = who.inetAddress.isSiteLocalAddress || who.inetAddress.hostAddress.orEmpty().startsWith("100.")
        val ok = near && asked.startsWith("GET /budgy-update ")
        who.getOutputStream().write("HTTP/1.1 ${if (ok) "200 OK" else "404 Not Found"}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".toByteArray())
        val pressed = "\nbudgy-asked:" in asked.lowercase()
        if (ok && (pressed || System.currentTimeMillis() - rangAt > 5_000)) { rangAt = System.currentTimeMillis(); thread { look(app, pressed) } }
        Unit
    } catch (e: IOException) { /* it hung up */ }

    /** Someone pressed Sync to phone: shown over whatever page of Budgy is open, else told in a notification (Android lets no app put a
     *  page over another). By itself: only a word, when something new came while Budgy is open. */
    private fun look(app: Context, pressed: Boolean) {
        val screen = Screen.front
        if (pressed && screen != null && !Cover.up && !OneSync.of.justNow) return screen.runOnUiThread { if (!screen.isDestroyed) screen.sync() }
        val form = FormPage(app)
        val had = form.mark
        val wrong = OneSync.of.run { Refresh.all(app) }
        Reminders.ring(app)
        if (wrong != null && wrong !is FormPage.Mostly) return
        if (pressed && screen == null) Notices.synced(app)
        else if (!pressed && form.mark != had) Screen.front?.runOnUiThread { Toast.makeText(app, "Budgy sent a new form", Toast.LENGTH_SHORT).show() }
    }
}
