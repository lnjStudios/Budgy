package com.lnjstudios.budgy

import android.content.Context
import java.io.File
import java.io.IOException
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID

/** Voice notes and bills: kept as a file until sent, then read by the model on the laptop like any from the chat. What the phone
 *  already knows goes in the caption (budgy/voice.py, `phone_said`), whose Amount (or Heard) also stands in today's figure until the laptop has read it. */
object Notes {
    const val VOICE = "voice note"
    const val BILL = "bill"
    private const val MOST = 20L * 1024 * 1024   // what Budgy takes from the chat

    fun folder(context: Context) = File(context.filesDir, "notes").apply { mkdirs() }

    /** Moves `made` in and saves the entry; throws an IOException worded for the user. `more`: other lines the form was filled with.
     *  `heard`: the amount is only what the phone made of a recording. */
    fun save(context: Context, made: File, what: String, mime: String, amount: String?, words: String, alert: String, more: String = "", heard: Boolean = false) {
        val (name, chat) = FormPage(context).whose() ?: throw IOException("Connect this phone to Budgy in Settings first.")
        if (made.length() > MOST) throw IOException("That file is over 20 MB, more than Budgy takes.")
        val kept = File(folder(context), "${UUID.randomUUID()}.${made.extension}")
        if (!made.renameTo(kept)) made.copyTo(kept)
        val detail = listOfNotNull(amount?.let { "₹$it" }, words.ifEmpty { null }, if (what == VOICE) "Voice note" else "Bill").joinToString(" · ")
        try { Store.of(context).add(caption(name, what, amount, words, alert, more, heard), detail, chat, kept.name, mime) }
        catch (e: android.database.SQLException) { kept.delete(); throw IOException("The phone could not save it. Try again.") }
        Sender.start(context)
    }

    /** `alert`: the bank's text, when the note is about a payment; only its shop and who sent it go along. */
    fun caption(name: String, what: String, amount: String?, words: String, alert: String, more: String = "", heard: Boolean = false, now: Long = System.currentTimeMillis()) = listOfNotNull(
        name, "Date: " + SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(Date(now)), "Sent: $what",
        amount?.let { (if (heard) "Heard: " else "Amount: ") + it }, more.ifEmpty { null }, Alerts.shop(alert)?.let { "Paid to: $it" }, alert.lines().first().trim().ifEmpty { null }?.let { "Alert from: ${it.take(40)}" },
        words.replace(Regex("\\s+"), " ").trim().ifEmpty { null }?.let { "Note: $it" }).joinToString("\n")

    /** One of the lines the form was filled with ("Amount: 150"), and all but the amount and note, which have boxes of their own. */
    fun line(about: String, name: String) = about.lines().firstOrNull { it.startsWith("$name: ") }?.substringAfter(": ")
    fun rest(about: String) = about.lines().filterNot { it.startsWith("Amount: ") || it.startsWith("Note: ") }.joinToString("\n")

    /** What was typed, if it is an amount: "1,200.50" -> "1200.50". */
    fun amount(typed: String) = typed.filterNot { it == ',' || it == '₹' || it.isWhitespace() }.takeIf { Regex("""\d{1,9}(\.\d{1,2})?""").matches(it) && it.toDouble() > 0 }
}
