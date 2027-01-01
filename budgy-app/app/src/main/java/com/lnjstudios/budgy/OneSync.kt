package com.lnjstudios.budgy

import java.io.IOException

/** One sync at a time, and one answer for everyone who asked. Asked again while one is under way (the server's button pressed twice, or its
 *  ring sent twice over a bad network), it goes once more, since the server waits for a fetch begun after its ring, and nobody hears before that. */
class OneSync(private val clock: () -> Long = System::currentTimeMillis) {
    private val lock = Object()
    private var busy = false
    private var again = false
    private var rounds = 0
    private var said: IOException? = null
    private var goodAt = Long.MIN_VALUE / 2

    /** The tick is still on show: another ring then is fetched for, quietly. */
    val justNow get() = synchronized(lock) { clock() - goodAt < 4_000 }

    /** What went wrong, or null. Once the form has come, a later try that fails does not take that back. */
    fun run(work: () -> IOException?): IOException? {
        synchronized(lock) {
            if (busy) {
                again = true
                val mine = rounds
                while (rounds == mine) lock.wait()
                return said
            }
            busy = true
        }
        var wrong: IOException? = null
        var good = false
        var left = 3
        try {
            do {
                synchronized(lock) { again = false }
                val now = work()
                val fine = now == null || now is FormPage.Mostly
                if (fine || !good) wrong = now
                good = good || fine
            } while (synchronized(lock) { again } && --left > 0)
        } finally {
            synchronized(lock) { busy = false; said = wrong; rounds++; if (good) goodAt = clock(); lock.notifyAll() }
        }
        return wrong
    }

    companion object { val of = OneSync() }
}
