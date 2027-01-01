package com.lnjstudios.budgy

import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import java.util.UUID

data class Entry(val id: String, val madeAt: Long, val body: String, val detail: String, val chat: String,
                 val sentAt: Long?, val error: String?, val file: String? = null, val mime: String? = null)

/** Every entry, saved here before anything is sent. `id` and `rev` are what the laptop will know it by (plan, step 2). */
class Store private constructor(context: Context) : SQLiteOpenHelper(context, "budgy.db", null, 2) {
    override fun onCreate(db: SQLiteDatabase) = db.execSQL(
        """CREATE TABLE entries (
            id TEXT PRIMARY KEY, rev INTEGER NOT NULL DEFAULT 1, made_at INTEGER NOT NULL,
            body TEXT NOT NULL,     -- the message Budgy reads, as the form wrote it
            detail TEXT NOT NULL,   -- the line shown in the list
            chat TEXT NOT NULL,     -- the Telegram group it goes to
            sent_at INTEGER, error TEXT,
            file TEXT, mime TEXT)   -- a voice note or a bill, in Notes.folder until it is sent; body is its caption"""
    )

    override fun onUpgrade(db: SQLiteDatabase, old: Int, new: Int) { if (old < 2) { db.execSQL("ALTER TABLE entries ADD COLUMN file TEXT"); db.execSQL("ALTER TABLE entries ADD COLUMN mime TEXT") } }

    fun add(body: String, detail: String, chat: String, file: String? = null, mime: String? = null): String {
        val id = UUID.randomUUID().toString()
        writableDatabase.insertOrThrow("entries", null, ContentValues().apply {
            put("id", id); put("made_at", System.currentTimeMillis()); put("body", body); put("detail", detail); put("chat", chat); put("file", file); put("mime", mime)
        })
        return id
    }

    fun waiting() = read("sent_at IS NULL", "made_at, rowid")
    fun since(time: Long) = read("made_at >= $time", "made_at DESC, rowid DESC")

    fun sent(id: String) = change(id, ContentValues().apply { put("sent_at", System.currentTimeMillis()); putNull("error") })
    fun failed(id: String, why: String) = change(id, ContentValues().apply { put("error", why) })

    private fun change(id: String, values: ContentValues) { writableDatabase.update("entries", values, "id = ?", arrayOf(id)) }

    private fun read(where: String, order: String): List<Entry> =
        readableDatabase.query("entries", arrayOf("id", "made_at", "body", "detail", "chat", "sent_at", "error", "file", "mime"), where, null, null, null, order).use { c: Cursor ->
            buildList {
                while (c.moveToNext()) add(Entry(c.getString(0), c.getLong(1), c.getString(2), c.getString(3), c.getString(4),
                    if (c.isNull(5)) null else c.getLong(5), c.getString(6), c.getString(7), c.getString(8)))
            }
        }

    companion object {
        @Volatile private var one: Store? = null
        fun of(context: Context): Store = one ?: synchronized(this) { one ?: Store(context.applicationContext).also { one = it } }
    }
}
