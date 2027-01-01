package com.lnjstudios.budgy

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.util.Calendar

/** What the laptop last said (budgy/phone.py, `glance`). Money in paise, days YYYY-MM-DD. */
class Figures(json: String, val at: Long) {
    class Plan(val left: Long, val free: Long, val spentToday: Long, val daysLeft: Int)
    class Line(val day: String, val kind: String, val name: String, val category: String, val account: String, val amount: Long)
    class Due(val key: String, val title: String, val amount: Long?, val day: String, val from: String)

    private val o = JSONObject(json)
    val day: String = o.getString("day")
    val plan = o.optJSONObject("plan")?.let { Plan(it.getLong("left_paise"), it.getLong("free_paise"), it.getLong("spent_today_paise"), it.getInt("days_left")) }
    val spentToday = o.getLong("spent_today_paise")
    val everyday = o.getLong("everyday_paise")
    val fixed = o.getLong("fixed_paise")
    val entries = o.getJSONArray("entries").objects().map { Line(it.getString("day"), it.getString("kind"), it.getString("name"), it.text("category"), it.text("account"), it.getLong("amount_paise")) }
    val reminders = dues(o.getJSONArray("reminders"))
    /** Hash of a message this phone sent -> waiting, counted (in the figures) or dropped. */
    val notes = o.getJSONArray("notes").let { a -> List(a.length()) { a.getJSONArray(it) } }.associate { it.getString(0) to it.getString(1) }

    /** What the laptop read a waiting one as, once it has: better than what was guessed here from a voice note or a bill. */
    private val read = o.getJSONArray("notes").let { a -> List(a.length()) { a.getJSONArray(it) } }.filter { it.length() > 3 }.associate { it.getString(0) to Effect(it.getLong(2), it.getLong(3)) }

    /** What one entry made here does to the figures, as Budgy counts it once approved. */
    class Effect(val spent: Long, val left: Long)

    /** What home shows. `dayLeft`, `monthLeft`: null with no plan to go by. */
    class Now(val spentToday: Long, val everyday: Long, val fixed: Long, val dayLeft: Long?, val dayFree: Long, val monthLeft: Long?, val daysLeft: Int)

    companion object {
        private fun JSONArray.objects() = List(length()) { getJSONObject(it) }
        private fun JSONObject.text(name: String) = if (isNull(name)) "" else getString(name)
        fun dues(all: JSONArray) = all.objects().map { Due(it.getString("key"), it.getString("title"), if (it.isNull("amount_paise")) null else it.getLong("amount_paise"), it.getString("day"), it.getString("from")) }
        private fun file(context: Context) = File(context.filesDir, "figures.json")

        @Volatile private var kept: Figures? = null
        fun last(context: Context): Figures? = kept ?: try {
            file(context).takeIf(File::exists)?.let { Figures(it.readText(), it.lastModified()) }.also { kept = it }
        } catch (e: org.json.JSONException) { null }

        fun keep(context: Context, json: String) {
            val fresh = try { Figures(json, System.currentTimeMillis()) } catch (e: org.json.JSONException) { throw IOException("Unexpected answer from the server. Update Budgy there.") }
            val aside = File(file(context).path + ".new")
            aside.writeText(json)
            if (!aside.renameTo(file(context))) throw IOException("Couldn't save the figures on this phone.")
            kept = fresh
        }

        fun day(time: Long): String = Calendar.getInstance().apply { timeInMillis = time }.let { "%04d-%02d-%02d".format(it.get(Calendar.YEAR), it.get(Calendar.MONTH) + 1, it.get(Calendar.DATE)) }

        fun hash(body: String) = MessageDigest.getInstance("SHA-256").digest(body.trim().toByteArray()).joinToString("") { "%02x".format(it) }.take(16)

        /** Reads the message phone_form.html wrote, the way budgy/voice.py's `phone_spends` does. */
        fun effect(body: String): Effect {
            val lines = body.lines().filter { ':' in it }.associate { it.substringBefore(':').trim().lowercase() to it.substringAfter(':').trim() }
            val paise = { words: String? -> Math.round((words?.replace(",", "")?.toDoubleOrNull() ?: 0.0) * 100) }
            val amount = paise(lines["amount"] ?: lines["heard"])
            val share = lines["share"].orEmpty()
            val part = Regex("split with .+?, their part (\\d+(?:\\.\\d{1,2})?)", RegexOption.IGNORE_CASE).matchEntire(share)
            return when {
                share.isEmpty() -> Effect(amount, -amount)
                part != null -> Effect(maxOf(0, amount - paise(part.groupValues[1])), -amount)
                share.startsWith("lent to ", true) -> Effect(0, -amount)
                share.endsWith(" paid me back", true) -> Effect(0, amount)
                share.startsWith("borrowed from ", true) && !lines["category"].isNullOrEmpty() -> Effect(amount, -amount)
                else -> Effect(0, 0)   // borrowed, or paid back: not yours
            }
        }

        /** The phone's entries the laptop has neither counted nor dropped, as far as it last said. */
        fun uncounted(last: Figures?, entries: List<Entry>) = entries.filter { last?.notes?.get(hash(it.body)).let { said -> said == null || said == "waiting" } }

        /** The laptop's figures brought up to `now`: a new day or month since, and what this phone has added.
         *  `limit`: what the laptop last let a day take, where that is newer than its figures (FormPage.limit). */
        fun now(last: Figures?, entries: List<Entry>, now: Long, limit: Long? = null): Now {
            val today = day(now)
            val month = today.take(7)
            val c = Calendar.getInstance().apply { timeInMillis = now }
            val sameMonth = last?.day?.take(7) == month
            val mine = uncounted(last, entries).filter { day(it.madeAt).startsWith(month) }
            fun of(e: Entry) = last?.read?.get(hash(e.body)) ?: effect(e.body)
            val effects = mine.map(::of)
            val spentToday = (if (last?.day == today) last.spentToday else 0) + mine.filter { day(it.madeAt) == today }.sumOf { of(it).spent }
            val everyday = (if (sameMonth) last!!.everyday else 0) + effects.sumOf { it.spent }
            val daysLeft = c.getActualMaximum(Calendar.DAY_OF_MONTH) - c.get(Calendar.DATE) + 1
            // A month the laptop has not told of yet: last month's plan stands in.
            val left = last?.plan?.let { (if (sameMonth) it.left else it.free) + effects.sumOf { e -> e.left } }
            val free = limit ?: left?.let { maxOf(0, it + spentToday) / daysLeft }
            return Now(spentToday, everyday, if (sameMonth) last!!.fixed else 0, free?.let { it - spentToday }, free ?: 0, left, daysLeft)
        }
    }
}
