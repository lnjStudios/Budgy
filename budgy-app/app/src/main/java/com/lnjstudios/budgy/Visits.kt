package com.lnjstudios.budgy

/** One use of a payment app, however it is interrupted: a fingerprint prompt, a keyboard or a quick look elsewhere
 *  does not end it. Fed Android's usage events in order; `ended` says when one is over. */
class Visits(private val apps: () -> Set<String>) {
    class Visit(val app: String, val from: Long, val to: Long)

    private var app: String? = null
    private var from = 0L
    private var left = 0L        // when it last went out of sight; 0 while it is in front
    private var wait = 0L

    /** A visit is on, or may be over soon: keep looking. */
    val going get() = app != null

    /** `pkg` came to the front. Returns the visit this ended, if another payment app took over. */
    fun shown(pkg: String, at: Long): Visit? {
        if (pkg in OVER) { if (app != null) { if (left == 0L) left = at; wait = LONG }; return null }
        if (pkg !in apps()) { hidden(at); return null }
        val before = if (app != null && (pkg != app || (left != 0L && at - left > wait))) finish() else null
        if (app == null) { app = pkg; from = at }
        left = 0
        return before
    }

    /** It went out of sight: another app, the home screen, or the screen went off. */
    fun hidden(at: Long, pkg: String? = null) {
        if (app == null || (pkg != null && pkg != app)) return
        if (left == 0L || pkg == null) wait = SHORT   // its own pause, after a prompt came over it, changes nothing
        if (left == 0L) left = at
    }

    /** The visit that is over by `now`, once. */
    fun ended(now: Long): Visit? = if (app != null && left != 0L && now - left > wait) finish() else null

    private fun finish() = Visit(app!!, from, if (left == 0L) from else left).also { app = null; left = 0 }

    companion object {
        private const val SHORT = 4_000L
        private const val LONG = 60_000L
        /** What Android puts over an app without your leaving it. */
        private val OVER = setOf("android", "com.android.systemui", "com.google.android.gms", "com.android.permissioncontroller", "com.google.android.permissioncontroller")
    }
}
