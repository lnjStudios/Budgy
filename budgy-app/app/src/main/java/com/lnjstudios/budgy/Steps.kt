package com.lnjstudios.budgy

import android.Manifest
import android.app.ActivityManager
import android.app.AppOpsManager
import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.os.Process
import android.provider.Settings as Android
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.View
import android.widget.Toast
import java.io.IOException
import kotlin.concurrent.thread

/** Everything Budgy needs switched on. `popup`: Android asks in a box over the app, so it can be asked straight away.
 *  `extra`: Budgy works without it. `say`: Budgy cannot always see that it was done, so the person can say so. */
class Step(val name: String, val why: String, val done: Boolean, val popup: Boolean = false, val extra: Boolean = false, val say: (() -> Unit)? = null, val open: () -> Unit)

class Steps(private val screen: Screen, private val changed: () -> Unit) {
    fun all() = listOfNotNull(
        Step("Budgy's form", "On the server open Prefs > Automation > Automate Phone > Sync to phone. Paste your link here, or use the QR.", FormPage(screen).ready, open = ::askLink),
        Step("Show notifications", "Budgy's own: to ask you what a payment was, and to remind you.", Build.VERSION.SDK_INT < 33 || has(Manifest.permission.POST_NOTIFICATIONS), true) { screen.requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1) },
        Step("Bank SMS", "Reads the amount and shop from bank messages. They stay on this phone.", has(Manifest.permission.RECEIVE_SMS), true) { screen.requestPermissions(arrayOf(Manifest.permission.RECEIVE_SMS), 2) },
        Step("Read payment notifications", "GPay's and the like, to see that you paid: turn on notification access for Budgy. It reads only the payment apps you pick.", listening()) {
            val own = Intent("android.settings.NOTIFICATION_LISTENER_DETAIL_SETTINGS").putExtra("android.provider.extra.NOTIFICATION_LISTENER_COMPONENT_NAME", ComponentName(screen, PaymentListener::class.java).flattenToString())
            go(own, Intent(Android.ACTION_NOTIFICATION_LISTENER_SETTINGS))
        },
        Step("Closing a payment app", "Turn on usage access for Budgy, to ask after small payments that bring no alert.", usage()) {
            go(Intent(Android.ACTION_USAGE_ACCESS_SETTINGS, own), Intent(Android.ACTION_USAGE_ACCESS_SETTINGS))
        },
        Step("Battery", "In App info open Battery (or Battery usage) and let Budgy run in the background, with no restrictions. If there is an Auto launch or Autostart switch, turn it on too. Otherwise the phone stops Budgy and payments are missed.", unlimited(), say = { settings.batterySaid = true; changed() }, open = ::appInfo),
        Step("Updates", "Let Budgy install its own new versions, so they arrive by themselves. It takes only ones signed with its own key.", screen.packageManager.canRequestPackageInstalls(), extra = true) {
            go(Intent(Android.ACTION_MANAGE_UNKNOWN_APP_SOURCES, own))
        }.takeIf { Update.on },
    )

    fun appInfo() = go(Intent(Android.ACTION_APPLICATION_DETAILS_SETTINGS, own))

    /** Refused twice, Android stops asking: only its settings page is left. */
    fun answered(permissions: Array<String>, results: IntArray) {
        if (results.any { it != PackageManager.PERMISSION_GRANTED } && permissions.none(screen::shouldShowRequestPermissionRationale)) appInfo()
    }

    /** The ways to connect: the link typed or pasted in its box, or its QR. `leave` closes the sheet they are in. */
    fun ways(leave: () -> Unit = {}): Array<View> {
        val wrong = screen.text("", 15f, R.color.spend_text, 500).apply { visibility = View.GONE; setPadding(screen.dp(4), screen.dp(10), 0, 0) }
        val box = screen.box("http://…:8767/phone/…", typed ?: FormPage(screen).link.orEmpty(), InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI)
        box.contentDescription = "Your link from Budgy"
        box.addTextChangedListener(object : TextWatcher {
            override fun afterTextChanged(s: Editable) { typed = s.toString(); wrong.visibility = View.GONE }
            override fun beforeTextChanged(s: CharSequence, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(s: CharSequence, start: Int, before: Int, count: Int) = Unit
        })
        val get = screen.button("Get the form") {
            val link = box.text.toString()
            if (FormPage.clean(link) == null) { wrong.text = if (link.isBlank()) "Paste your link first, or use the QR." else "That is not a Budgy phone link."; wrong.visibility = View.VISIBLE }
            else { leave(); connect(link) { wrong -> if (wrong == null) typed = null } }
        }
        fun scan(name: String, picture: Boolean) = screen.button(name, main = false) { leave(); screen.startActivity(ScanActivity.intent(screen, picture)) }
        return arrayOf(box, wrong, get, screen.or(), scan("Scan the QR", false), scan("Choose from gallery", true))
    }
    private var typed: String? = null   // kept while the screen redraws, as when coming back from the chat the link is in

    fun askLink() {
        typed = null
        val sheet = Sheet(screen, "Connect to Budgy", "On the server: Prefs > Automation > Automate Phone > Sync to phone")
        sheet.fill(*ways(sheet::dismiss)).show()
    }

    /** Fetches the form with a link, or what the QR said, then today's figures; says how it went, `after` too: what went wrong, or null.
     *  `aloud`: also in a passing message, for screens that do not show it themselves. */
    fun connect(typed: String, aloud: Boolean = true, after: (String?) -> Unit) {
        val app = screen.applicationContext
        thread {
            val wrong = try { FormPage(app).fetch(typed); null } catch (e: IOException) { e.message }
            if (wrong == null) try { Refresh.now(app) } catch (e: IOException) { /* home says why */ }
            screen.runOnUiThread {
                if (aloud || screen.isDestroyed) Toast.makeText(app, wrong ?: "The form is ready", Toast.LENGTH_LONG).show()
                Sender.start(app)
                if (!screen.isDestroyed) { changed(); after(wrong) }
            }
        }
    }

    private val settings = Settings(screen)
    private val own = Uri.parse("package:${screen.packageName}")
    private fun has(permission: String) = screen.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED
    private fun listening() = Android.Secure.getString(screen.contentResolver, "enabled_notification_listeners").orEmpty()
        .split(":").any { ComponentName.unflattenFromString(it) == ComponentName(screen, PaymentListener::class.java) }
    @Suppress("DEPRECATION")
    private fun usage() = screen.getSystemService(AppOpsManager::class.java)
        .checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), screen.packageName) == AppOpsManager.MODE_ALLOWED
    /** Android's own list says so, or the person does: a maker's own battery page may not tell Android. */
    private fun unlimited() = (settings.batterySaid || screen.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(screen.packageName)) &&
        (Build.VERSION.SDK_INT < 28 || !screen.getSystemService(ActivityManager::class.java).isBackgroundRestricted)

    /** The first of these pages this phone has. */
    private fun go(vararg pages: Intent) {
        for (page in pages) try { screen.startActivity(page); return } catch (e: ActivityNotFoundException) { /* the next */ } catch (e: SecurityException) { /* the next */ }
        Toast.makeText(screen, "This phone has no such page. Look in its settings.", Toast.LENGTH_LONG).show()
    }
}
