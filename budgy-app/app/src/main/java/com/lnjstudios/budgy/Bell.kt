package com.lnjstudios.budgy

import android.content.Context
import java.io.IOException
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import kotlin.concurrent.thread

/** Hears Budgy on the laptop say it has something new, as it starts or from Sync to phone (budgy/phone.py, `push`). The ring carries nothing:
 *  the phone then fetches with its own saved link, so a stranger on the Wi-Fi could at most make it look once more. Hosted by PaymentListener. */
class Bell(private val context: Context) {
    private val door = ServerSocket()

    fun start() = thread(name = "bell") {
        try {
            door.reuseAddress = true
            door.bind(InetSocketAddress(PORT))
            while (true) door.accept().use(::answer)
        } catch (e: IOException) { /* closed, or another Budgy has the port: the hourly look goes on */ }
    }

    fun stop() = try { door.close() } catch (e: IOException) { }

    private fun answer(who: Socket) = try {
        who.soTimeout = 3_000
        val asked = ByteArray(200).let { String(it, 0, maxOf(0, who.getInputStream().read(it)), Charsets.ISO_8859_1) }
        val near = who.inetAddress.isSiteLocalAddress || who.inetAddress.hostAddress.orEmpty().startsWith("100.")
        val ok = near && asked.startsWith("GET /budgy-update ")
        who.getOutputStream().write("HTTP/1.1 ${if (ok) "200 OK" else "404 Not Found"}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".toByteArray())
        if (ok && System.currentTimeMillis() - rangAt > 5_000) { rangAt = System.currentTimeMillis(); thread { look() } }
        Unit
    } catch (e: IOException) { /* it hung up */ }

    private fun look() {
        try { Refresh.now(context, all = true) } catch (e: IOException) { android.util.Log.i("Budgy", "rung, but: ${e.message}") }
        Reminders.ring(context)
    }

    private companion object {
        const val PORT = 8768   // budgy/phone.py's APP_PORT
        @Volatile var rangAt = 0L
    }
}
