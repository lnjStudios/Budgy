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
        list.addView(text("Step ${all.indexOf(step) + 1} of ${all.size}", 16f, R.color.dim))
        list.addView(card(text(step.name, 24f, weight = 600), text(step.why, 17f, R.color.dim).apply { setPadding(0, dp(10), 0, 0) }, top = 28).apply { setPadding(dp(24), dp(24), dp(24), dp(24)) })
        if (step.name == all[0].name) steps.ways().forEach(list::addView)
        else list.addView(button(if (step.ask != null) "Allow" else "Open settings") { if (step.ask != null && step.name in asked && !shouldShowRequestPermissionRationale(step.ask)) steps.appInfo() else step.open() })
        step.say?.let { list.addView(button("Done", main = false, tap = it)) }
        if (step.name != all[0].name && step.ask == null && step.say == null && !step.extra) list.addView(text("Says “Restricted setting”? Open App info, tap ⋮ > Allow restricted settings, then try again.", 15f, R.color.dim).apply { setPadding(dp(4), dp(20), dp(4), 0); setOnClickListener { steps.appInfo() } })
        list.addView(text("Skip", 17f, R.color.dim, 500).apply { gravity = Gravity.CENTER; setPadding(0, dp(18), 0, dp(18)); press(20) { skipped += step.name; draw() } })
        if (step.ask != null && asked.add(step.name)) step.open()   // Android's own box, straight away
    }
}
