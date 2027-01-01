package com.lnjstudios.budgy

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.util.Base64

/** The person's own form, made by Budgy (budgy/phone.py) and fetched by their secret link. The last good one is
 *  kept, so the app works with the laptop off. It carries the bot token. */
class FormPage(private val context: Context) {
    private val file = File(context.filesDir, "form.html")
    private val prefs = context.getSharedPreferences("form", Context.MODE_PRIVATE)

    val link: String? get() = prefs.getString("link", null)
    val fetchedAt: Long get() = prefs.getLong("at", 0)
    /** When Budgy last answered, with a new form or without one. */
    val toldAt: Long get() = maxOf(fetchedAt, prefs.getLong("limit_at", 0))
    val ready: Boolean get() = file.exists()
    val token: String? get() = if (ready) token(file.readText()) else null

    /** Their name in Budgy and the chat it reads. */
    fun whose(): Pair<String, String>? = if (ready) whose(file.readText()) else null

    fun html(alert: String, light: Boolean): String = fill(file.readText(), alert).let { if (light) it.replaceFirst("<html ", "<html data-theme=\"light\" ") else it }

    /** The link, at the laptop's Tailscale address once Budgy has told it: works from anywhere, and encrypted. */
    private var away: String?
        get() = prefs.getString("away", null)
        set(value) = prefs.edit().putString("away", value).apply()

    /** Tells this form from another. */
    val mark: String get() = if (ready) Update.hash(file) else ""

    /** Whether the laptop has a newer form than this, as far as it last said. */
    var behind = false; private set

    /** What the laptop last let a day take, in paise, when that is newer than its figures: it goes over plain Wi-Fi too, they do not. */
    fun limit(last: Figures?): Long? = prefs.getLong("limit", -1).takeIf { it >= 0 && prefs.getLong("limit_at", 0) > (last?.at ?: 0) }

    /** Budgy's reminders, as it last told them: they go over plain Wi-Fi too. */
    fun reminders(last: Figures?): List<Figures.Due> = prefs.getString("due", null)?.takeIf { prefs.getLong("limit_at", 0) > (last?.at ?: 0) }?.let { Figures.dues(org.json.JSONArray(it)) } ?: last?.reminders.orEmpty()

    /** Fetches and keeps the form; throws an IOException worded for the user. Not on the main thread. */
    fun fetch(typed: String? = link) {
        val given = clean(typed.orEmpty()) ?: throw IOException("Not a valid Budgy link. It looks like http://100.x.x.x:8767/phone/…")
        val there = away(typed.orEmpty())
        // Its Tailscale address first: encrypted, and never a stranger's machine on another Wi-Fi.
        val answer = if (there != null && tried(there)) try { ask(there) } catch (e: Unreachable) { down = there; ask(given) } else if (there != null) ask(given) else if (given == link) anywhere("") else ask(given)
        val page = unpack(answer) ?: throw IOException("Unexpected answer from the server. Update Budgy there.")
        val fresh = File(file.path + ".new")
        fresh.writeText(page)
        if (!fresh.renameTo(file)) throw IOException("Couldn't save the form on this phone.")
        if (given != link || there != null) away = there
        prefs.edit().putString("link", given).putLong("at", System.currentTimeMillis()).apply()
    }

    /** Today's figures, as Budgy's JSON. Asked over plain Wi-Fi, Budgy only says where to ask on Tailscale. */
    fun today(): String {
        val answer = anywhere("/today")
        val said = try { org.json.JSONObject(answer) } catch (e: org.json.JSONException) { throw IOException("Unexpected answer from the server. Update Budgy there.") }
        // A Budgy from before it said so: after six hours.
        behind = if (said.has("form")) !said.isNull("form") && said.getString("form") != mark else System.currentTimeMillis() - fetchedAt > 6 * 3_600_000L
        val at = said.optString("tailscale")
        if (at.isEmpty()) return answer
        if (said.has("limit_paise")) prefs.edit().putLong("limit", if (said.isNull("limit_paise")) -1 else said.getLong("limit_paise")).putLong("limit_at", System.currentTimeMillis()).putString("due", said.optJSONArray("reminders")?.toString()).apply()
        val there = clean("http://$at/phone/" + link!!.substringAfterLast('/')) ?: throw IOException("The server sent an address that isn't on Tailscale.")
        away = there
        return try { if (!tried(there)) throw Unreachable() else ask("$there/today") } catch (e: Unreachable) { throw Near() }
    }

    private var down: String? = null     // did not answer a moment ago: each try takes seconds

    /** Whether a Tailscale address is worth asking: with no VPN up at all it only costs those seconds. */
    @Suppress("DEPRECATION")
    private fun tried(there: String) = there != down && context.getSystemService(ConnectivityManager::class.java).run { allNetworks.any { getNetworkCapabilities(it)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true } }

    private fun anywhere(path: String): String {
        away?.takeIf(::tried)?.let { try { return ask(it + path) } catch (e: Unreachable) { down = it /* Tailscale is off, or its address changed */ } }
        return ask((link ?: throw IOException("Not connected to the server yet.")) + path)
    }

    private fun ask(link: String): String {
        return try {
            val c = URL(link).openConnection() as HttpURLConnection
            try {
                c.instanceFollowRedirects = false; c.connectTimeout = 6_000; c.readTimeout = 15_000
                if (c.responseCode == 404) throw Said("This link no longer works. Scan the QR code again, or update Budgy on the server.")
                if (c.responseCode != 200) throw Said(c.errorStream?.bufferedReader()?.readText()?.take(200) ?: "The server answered with error ${c.responseCode}.")
                c.inputStream.bufferedReader().readText()
            } finally { c.disconnect() }
        } catch (e: Said) { throw e } catch (e: IOException) {
            throw Unreachable()
        }
    }

    /** Again and again while Budgy does not answer, for that many milliseconds. */
    fun <T> patiently(most: Long, work: () -> T): T {
        val end = System.currentTimeMillis() + most
        while (true) try { return work() } catch (e: Unreachable) {
            if (System.currentTimeMillis() > end) throw e
            Thread.sleep(1_500); down = null
        }
    }

    private class Unreachable : IOException("Couldn't reach the server. Check that Budgy is running there and Tailscale is on.")

    /** The form came, something else did not. */
    open class Mostly(said: String) : IOException(said)

    /** The server is on this Wi-Fi and gave what it gives there; the figures it sends only over Tailscale. */
    class Near : Mostly("Form and reminders are up to date. Turn on Tailscale to sync this month's figures.")

    private class Said(why: String) : IOException(why)

    companion object {
        private const val SLOT = "{v=alert}"
        private val HOME = Regex("""http://(192\.168\.\d{1,3}|10\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[01])\.\d{1,3}|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3})\.\d{1,3}:\d{2,5}/phone/[\w-]{20,64}""")
        private val TOKEN = Regex("""<meta name="bot-token" content="(\d{5,}:[\w-]{30,})">""")

        /** The link, also out of Prefs' QR (…budgy-update?link=http://…). Only home and Tailscale addresses. */
        fun clean(typed: String): String? {
            val link = typed.trim().substringAfter("link=").substringBefore('&').replace("%3A", ":", true).replace("%2F", "/", true)
            return link.takeIf(HOME::matches)
        }

        /** The same link at the laptop's Tailscale address, when the QR carries one (…&away=100.x.x.x:8767). */
        fun away(typed: String): String? {
            val at = typed.substringAfter("&away=", "").substringBefore('&').replace("%3A", ":", true).takeIf { it.startsWith("100.") } ?: return null
            return clean("http://$at/phone/" + (clean(typed) ?: return null).substringAfterLast('/'))
        }

        fun unpack(answer: String): String? {
            if (!answer.startsWith("BUDGY:")) return null
            val page = try { String(Base64.getMimeDecoder().decode(answer.substring(6)), Charsets.UTF_8) } catch (e: IllegalArgumentException) { return null }
            return page.takeIf { SLOT in it }
        }

        fun fill(page: String, alert: String) = page.replaceFirst(SLOT, alert.replace("&", "&amp;").replace("<", "&lt;"))

        /** Out of the page's own script, which phone.py packs. */
        fun whose(page: String): Pair<String, String>? = try {
            val code = String(Base64.getMimeDecoder().decode(page.substringAfter("id=\"code\">", "").substringBefore("</script>")), Charsets.UTF_8)
            org.json.JSONObject(code.lineSequence().first { it.startsWith("const BUDGY = ") }.removePrefix("const BUDGY = ").removeSuffix(";")).let { it.getString("name") to it.getString("chat") }
        } catch (e: IllegalArgumentException) { null } catch (e: NoSuchElementException) { null } catch (e: org.json.JSONException) { null }

        fun token(page: String) = TOKEN.find(page)?.groupValues?.get(1)
    }
}
