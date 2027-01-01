package com.lnjstudios.budgy

import android.os.Bundle
import android.view.Gravity
import android.widget.LinearLayout

/** The first run: whatever is still off, one at a time, moving on by itself as each is switched on. */
class SetupActivity : Screen() {
    private lateinit var list: LinearLayout
    private val steps by lazy { Steps(this, ::draw) }
    private val skipped = mutableSetOf<String>()
    private val asked = mutableSetOf<String>()

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        state?.getStringArrayList("skipped")?.let(skipped::addAll)
        state?.getStringArrayList("asked")?.let(asked::addAll)
        list = page()
    }

    override fun onSaveInstanceState(state: Bundle) {
        super.onSaveInstanceState(state)
        state.putStringArrayList("skipped", ArrayList(skipped)); state.putStringArrayList("asked", ArrayList(asked))
    }

    override fun onResume() { super.onResume(); draw() }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<String>, results: IntArray) = draw()

    private fun draw() {
        val all = steps.all()
        val step = all.firstOrNull { !it.done && it.name !in skipped }
        if (step == null) { settings.welcomed = true; finish(); return }
        list.removeAllViews()
        list.addView(text("Set up Budgy", 28f, weight = 600))
        list.addView(text("${all.indexOf(step) + 1} of ${all.size}", 16f, R.color.dim))
        list.addView(card(text(step.name, 24f, weight = 600), text(step.why, 17f, R.color.dim).apply { setPadding(0, dp(10), 0, 0) }, top = 28).apply { setPadding(dp(24), dp(24), dp(24), dp(24)) })
        if (step.name == all[0].name) steps.ways().forEach(list::addView)
        else list.addView(button(if (step.popup) "Allow" else if (step.say != null) "Open App info" else "Open") { if (step.popup && step.name in asked && !shouldAsk(step)) steps.appInfo() else step.open() })
        step.say?.let { list.addView(button("I've allowed it", main = false, tap = it)) }
        if (step.name != all[0].name && !step.popup && step.say == null && !step.extra) list.addView(text("If Android says “Restricted setting”: open App info, then ⋮ > Allow restricted settings, and come back.", 15f, R.color.dim).apply { setPadding(dp(4), dp(20), dp(4), 0); setOnClickListener { steps.appInfo() } })
        list.addView(text("Not now", 17f, R.color.dim, 500).apply { gravity = Gravity.CENTER; setPadding(0, dp(18), 0, dp(18)); press(20) { skipped += step.name; draw() } })
        if (step.popup && asked.add(step.name)) step.open()   // Android's own box, straight away
    }

    /** Android would still show its box (after two refusals it does nothing). */
    private fun shouldAsk(step: Step) = shouldShowRequestPermissionRationale(if (step.name == "Bank SMS") android.Manifest.permission.RECEIVE_SMS else "android.permission.POST_NOTIFICATIONS")
}
