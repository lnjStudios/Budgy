package com.lnjstudios.budgy

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Base64
import java.util.Calendar

class LogicTest {
    private val sbi = "Dear UPI user A/C X1234 debited by 150.0 on date 16Dec26 trf to RAMESH KUMAR Refno 123456789012. -SBI"

    @Test fun payments() {
        assertTrue(Alerts.isPayment(sbi))
        assertTrue(Alerts.isPayment("₹40 paid to Chai Point\nUPI Lite"))
        for (no in listOf("Your OTP for a txn of Rs 500 is 123456, to be debited", "Rs 200 debited, now reversed", "Asha paid you ₹300",
            "Rs 649 will be debited on 5 Jan for autopay", "Payment of Rs 90 failed", "Your bill is ready"))
            assertFalse(no, Alerts.isPayment(no))
    }

    @Test fun amounts() {
        assertEquals("150", Alerts.amount(sbi))
        assertEquals("1500.50", Alerts.amount("Rs.1,500.50 spent on card"))
        assertEquals("40", Alerts.amount("₹40 paid"))
        assertNull(Alerts.amount("You paid someone"))
    }

    @Test fun shops() {
        assertEquals("RAMESH KUMAR", Alerts.shop(sbi)); assertEquals("Chai Point", Alerts.shop("₹40 paid to Chai Point\nUPI Lite")); assertNull(Alerts.shop("Rs 40 debited"))
    }

    @Test fun moneyHeard() {
        for ((words, amount) in mapOf("lunch 150 from SBI" to "150", "biryani 150 and panipuri 50" to "200", "2 chai 40 rupees" to "40", "₹1,200.50 at DMart" to "1200.50",
            "at 7 pm auto 90" to "90", "chai 5" to "5", "2k rent to Asha" to "2000", "डेढ़ किलो आलू ६० रुपये" to "60", "চা ২০ টাকা" to "20", "5:30 train ₹15" to "15", "3 thousand 500" to "3500",
            "1st class ticket 85" to "85", "20 rs ka samosa" to "20", "₹5 pen and 2 books" to "5"))
            assertEquals(words, amount, Heard.amount(words))
        for (none in listOf("lunch at the office", "", "at 7 pm")) assertNull(none, Heard.amount(none))
    }

    @Test fun notesSayWhatThePhoneKnows() {
        assertEquals("Mou\nDate: 2027-01-01 13:05:00\nSent: voice note\nAmount: 150\nPaid to: RAMESH KUMAR\nAlert from: JD-SBIUPI-S",
            Notes.caption("Mou", Notes.VOICE, "150", "", "JD-SBIUPI-S\n$sbi", now = at(1, 13, 5)))
        val bill = Notes.caption("Mou", Notes.BILL, null, " split\nwith Asha ", "", now = at(1, 13, 5))
        assertEquals("Mou\nDate: 2027-01-01 13:05:00\nSent: bill\nNote: split with Asha", bill)
        assertEquals(0L, Figures.effect(bill).spent)
        // What the form was already filled with goes along; an amount only heard is not passed off as typed.
        val form = "Amount: 300\nCategory: Dinner\nNote: with Asha\nShare: split with Asha, their part 100"
        assertEquals("300", Notes.line(form, "Amount")); assertNull(Notes.line(form, "Tags"))
        val spoken = Notes.caption("Mou", Notes.VOICE, "300", "with Asha", "", Notes.rest(form), heard = true, now = at(1, 13, 5))
        assertEquals("Mou\nDate: 2027-01-01 13:05:00\nSent: voice note\nHeard: 300\nCategory: Dinner\nShare: split with Asha, their part 100\nNote: with Asha", spoken)
        assertEquals(20_000L to -30_000L, Figures.effect(spoken).let { it.spent to it.left })
        assertEquals("1200.50", Notes.amount(" ₹1,200.50")); for (no in listOf("", "0", "12.345", "x")) assertNull(no, Notes.amount(no))
    }

    @Test fun whoseForm() {
        val code = Base64.getMimeEncoder().encodeToString("\nconst BUDGY = {\"name\": \"Mou; Das\", \"chat\": \"-100123\"};\nconst x = 1;".toByteArray())
        assertEquals("Mou; Das" to "-100123", FormPage.whose("<script type=\"text/plain\" id=\"code\">\n$code\n</script>"))
        assertNull(FormPage.whose("<html></html>"))
    }

    @Test fun versions() {
        val new = Update.read("""{"code": 10, "name": "0.10", "file": "Budgy-0.10.apk", "sha256": "AB", "news": ""}""")!!
        assertEquals(10 to "0.10", new.code to new.name)
        for (no in listOf("<html>", "{}", """{"code": 10, "name": "x", "file": "../x.apk", "sha256": "ab"}""")) assertNull(no, Update.read(no))
    }

    @Test fun senders() {
        assertTrue(Alerts.fromBank("JD-SBIUPI-S"))
        assertFalse(Alerts.fromBank("VM-OFFERS-P"))
        assertFalse(Alerts.fromBank("+919800000000"))
    }

    @Test fun onePaymentAsksOnce() {
        val t = Twins()
        assertTrue(t.isNew("sms", "Rs 15 debited, ref 1", 0))
        assertFalse("the app says it too", t.isNew("app", "₹15 paid", 5_000))
        assertTrue("a second ₹15 is a second payment", t.isNew("sms", "Rs 15 debited, ref 2", 60_000))
        assertFalse(t.isNew("app", "₹15 paid to metro", 61_000))
        assertFalse("posted again", t.isNew("app", "₹15 paid to metro", 62_000))
        assertTrue(t.isNew("app", "₹90 paid", 63_000))
        assertTrue("long after", t.isNew("sms", "Rs 90 debited", 600_000))
    }

    @Test fun links() {
        val key = "abcdefghijklmnopqrstuvwx-_12"
        for (host in listOf("192.168.1.5", "10.0.2.2", "172.20.0.3", "100.101.102.103"))
            assertEquals("http://$host:8767/phone/$key", FormPage.clean(" http://$host:8767/phone/$key "))
        assertEquals("http://10.0.0.2:8767/phone/$key", FormPage.clean("http://localhost:8080/budgy-update?link=http%3A%2F%2F10.0.0.2%3A8767%2Fphone%2F$key"))
        for (no in listOf("http://example.com:8767/phone/$key", "http://8.8.8.8:8767/phone/$key", "http://100.20.0.1:8767/phone/$key", "http://10.0.0.2:8767/other/$key", ""))
            assertNull(no, FormPage.clean(no))
    }

    @Test fun whatTheQrSays() {
        val key = "abcdefghijklmnopqrstuvwx-_12"
        val words = "http://localhost:8080/budgy-update?link=http%3A%2F%2F192.168.1.9%3A8767%2Fphone%2F$key"
        assertEquals("http://192.168.1.9:8767/phone/$key", FormPage.clean("$words&away=100.64.0.9:8767"))
        assertEquals("http://100.64.0.9:8767/phone/$key", FormPage.away("$words&away=100.64.0.9:8767"))
        assertNull(FormPage.away(words))
        for (no in listOf("8.8.8.8:8767", "100.20.0.1:8767", "100.64.0.9:8767/x?", "")) assertNull(no, FormPage.away("$words&away=$no"))
        val dots = com.google.zxing.qrcode.QRCodeWriter().encode(words, com.google.zxing.BarcodeFormat.QR_CODE, 300, 300)
        for (flip in listOf(false, true)) {
            val pixels = IntArray(300 * 300) { if (dots.get(it % 300, it / 300) != flip) 0 else 0xFFFFFF }
            assertEquals(words, ScanActivity.decode(com.google.zxing.RGBLuminanceSource(300, 300, pixels)))
        }
        assertNull(ScanActivity.decode(com.google.zxing.RGBLuminanceSource(300, 300, IntArray(300 * 300) { 0xFFFFFF })))
    }

    @Test fun form() {
        val page = """<meta name="bot-token" content="12345678:${"a".repeat(35)}"><textarea>{v=alert}</textarea>"""
        assertEquals(page, FormPage.unpack("BUDGY:" + Base64.getEncoder().encodeToString(page.toByteArray())))
        assertNull(FormPage.unpack("<html>a login page</html>"))
        assertEquals("12345678:" + "a".repeat(35), FormPage.token(page))
        assertTrue("$1 &amp; &lt;/textarea>" in FormPage.fill(page, "$1 & </textarea>"))
    }

    private fun at(day: Int, hour: Int, minute: Int = 0) = Calendar.getInstance().apply { clear(); set(2027, Calendar.JANUARY, day, hour, minute) }.timeInMillis   // the 1st is a Friday

    @Test fun reminders() {
        val r = Reminder("a", "Commute today?", 600, Settings.WEEKDAYS)
        assertEquals(at(1, 10), r.next(at(1, 9)))
        assertEquals("rung: Monday next", at(4, 10), r.next(at(1, 10)))
        assertEquals("same day next week", at(8, 10), r.copy(days = setOf(Calendar.FRIDAY)).next(at(1, 10)))
        assertNull(r.copy(days = emptySet()).next(at(1, 9)))
        assertNull(r.copy(on = false).next(at(1, 9)))
        assertEquals(listOf(r), Reminders.read(Reminders.write(listOf(r))))
        val tea = Reminder("b", "Tea?", 17 * 60, Settings.WEEKDAYS)
        assertEquals(listOf(r), Reminders.due(listOf(r, tea), at(1, 9, 59), at(1, 10)))
        assertEquals("already rung", emptyList<Reminder>(), Reminders.due(listOf(r, tea), at(1, 10), at(1, 10, 5)))
        assertEquals("phone was off a while", listOf(r), Reminders.due(listOf(r, tea), at(1, 8), at(1, 11)))
        assertEquals("too long ago", listOf(tea), Reminders.due(listOf(r, tea), at(1, 8), at(1, 18)))
        assertEquals("clock put back", emptyList<Reminder>(), Reminders.due(listOf(r, tea), at(4, 12), at(1, 11)))
    }

    private val pay = "pay.app"
    private fun visits() = Visits { setOf(pay, "other.pay") }

    @Test fun aVisitEndsOnce() {
        val v = visits()
        assertNull(v.shown(pay, 1_000))
        assertNull("still open", v.ended(60_000))
        v.hidden(20_000, pay)              // its own pause, then the home screen
        v.shown("launcher", 20_100)
        assertNull(v.ended(22_000))
        val over = v.ended(25_000)!!
        assertEquals(listOf(pay, 1_000L, 20_000L), listOf(over.app, over.from, over.to))
        assertNull(v.ended(90_000)); assertFalse(v.going)
    }

    @Test fun promptsAndScreensInsideAreOneVisit() {
        val v = visits()
        v.shown(pay, 1_000)
        v.hidden(3_000, pay); assertNull(v.shown(pay, 3_050))          // from one of its screens to the next
        v.hidden(4_000, pay); v.shown("com.android.systemui", 4_010)   // the fingerprint prompt, for a while
        assertNull(v.ended(24_000)); assertNull(v.shown(pay, 24_000))
        v.shown("some.bank", 30_000); assertNull(v.shown(pay, 33_000)) // a quick look elsewhere
        v.hidden(40_000)                                               // the screen went off
        assertEquals(1_000L to 40_000L, v.ended(45_000)!!.let { it.from to it.to })
    }

    @Test fun oneAppAfterAnother() {
        val v = visits()
        v.shown(pay, 1_000)
        assertEquals(pay, v.shown("other.pay", 9_000)!!.app)
        v.hidden(20_000)
        assertEquals("back after it was over: a new one", 9_000L, v.shown("other.pay", 60_000)!!.from)
        assertTrue(v.going)
    }

    @Test fun effects() {
        fun e(more: String) = Figures.effect("Mou\nDate: 2027-01-01 13:05\nAmount: 1200.50\n$more").let { it.spent to it.left }
        assertEquals(120_050L to -120_050L, e("Category: Lunch"))
        assertEquals(80_050L to -120_050L, e("Category: Lunch\nShare: split with Asha, their part 400"))
        assertEquals(0L to -120_050L, e("Share: lent to Asha"))
        assertEquals(0L to 120_050L, e("Share: Asha paid me back"))
        assertEquals(0L to 0L, e("Share: paid Asha back"))
        assertEquals(0L to 0L, e("Share: borrowed from Asha"))
        assertEquals(120_050L to -120_050L, e("Category: Lunch\nShare: borrowed from Asha"))
    }

    private fun entry(body: String, madeAt: Long) = Entry(body, madeAt, body, "", "", madeAt, null)

    @Test fun figuresCountEachEntryOnce() {
        val counted = entry("Mou\nAmount: 100", at(10, 9)); val dropped = entry("Mou\nAmount: 7", at(10, 9))
        val waiting = entry("Mou\nAmount: 50", at(10, 10)); val fresh = entry("Mou\nAmount: 30 ", at(10, 11))
        val said = Figures("""{"day":"2027-01-10","plan":{"left_paise":2200000,"free_paise":3000000,"spent_today_paise":10000,"days_left":22},
            "spent_today_paise":10000,"everyday_paise":800000,"fixed_paise":1500000,"entries":[],"reminders":[],
            "notes":[["${Figures.hash(counted.body)}","counted"],["${Figures.hash(dropped.body)}","dropped"],["${Figures.hash(waiting.body)}","waiting"]]}""", 0)
        val all = listOf(counted, dropped, waiting, fresh)
        assertEquals(listOf(waiting, fresh), Figures.uncounted(said, all))
        val n = Figures.now(said, all, at(10, 12))
        assertEquals(18_000L, n.spentToday); assertEquals(808_000L, n.everyday); assertEquals(2_192_000L, n.monthLeft)
        assertEquals((2_192_000L + 18_000) / 22, n.dayFree); assertEquals(n.dayFree - 18_000, n.dayLeft)
        // Read by the laptop meanwhile: its word on a waiting one, not what the phone made of it.
        val read = Figures("""{"day":"2027-01-10","spent_today_paise":0,"everyday_paise":0,"fixed_paise":0,"entries":[],"reminders":[],"notes":[["${Figures.hash(waiting.body)}","waiting",7000,-9000]]}""", 0)
        assertEquals(7_000L, Figures.now(read, listOf(waiting), at(10, 12)).spentToday)
        val next = Figures.now(said, all, at(11, 9))       // the next morning, the laptop still off
        assertEquals(0L, next.spentToday); assertEquals(2_192_000L / 21, next.dayLeft)
        val feb = Figures.now(said, all, at(32, 9))        // the next month: last month's plan, nothing spent
        assertEquals(0L, feb.everyday); assertEquals(0L, feb.fixed); assertEquals(3_000_000L / 28, feb.dayLeft)
        val none = Figures.now(null, all, at(10, 12))
        assertEquals(18_700L, none.spentToday); assertNull(none.dayLeft)
        // Only the daily limit ever came (Tailscale off): less what was spent here.
        val bare = Figures.now(null, all, at(10, 12), 75_000)
        assertEquals(75_000L, bare.dayFree); assertEquals(75_000L - 18_700, bare.dayLeft); assertNull(bare.monthLeft)
    }

    @Test fun noticesAreKept() {
        val all = listOf(Notice(7, "closed", "Used Google Pay", "Made any payments?", at = 5), Notice(8, "payment", "₹150 · what was it?", "SBI: \"x\"", "SBI\nx", 6))
        assertEquals(all, Notices.read(Notices.write(all)))
    }

    @Test fun words() {
        assertEquals("₹1,23,456", inr(12_345_600)); assertEquals("₹0", inr(0)); assertEquals("−₹1,000", inr(-100_000)); assertEquals("₹99", inr(9_900))
        assertEquals("Today", dayWords("2027-01-01", at(1, 9))); assertEquals("Tomorrow", dayWords("2027-01-02", at(1, 9)))
        assertEquals("22nd Jan", dayWords("2027-01-22", at(1, 9))); assertEquals("11th Mar", dayWords("2027-03-11", at(1, 9)))
    }

    /** A photo of a sheet with these corners (0 to 1): `table` and `paper` are how bright each is, with grain, shade across it and printed lines. */
    private fun photo(corners: FloatArray?, table: Int, paper: Int, w: Int = 120, h: Int = 160): IntArray {
        val noise = java.util.Random(7)
        fun inside(x: Float, y: Float): Boolean {
            val c = corners ?: return false
            return (0..3).all { i -> val n = (i + 1) % 4; (c[n * 2] - c[i * 2]) * (y - c[i * 2 + 1]) - (c[n * 2 + 1] - c[i * 2 + 1]) * (x - c[i * 2]) >= 0 }
        }
        return IntArray(w * h) { i ->
            val x = i % w; val y = i / w
            val print = y % 9 < 2 && x % 7 < 4
            val base = if (inside(x / (w - 1f), y / (h - 1f))) paper - (if (print) 90 else 0) else table
            (base - 30 * x / w + noise.nextInt(17) - 8).coerceIn(0, 255)
        }
    }

    @Test fun billsAreFound() {
        val upright = floatArrayOf(.2f, .12f, .8f, .12f, .8f, .9f, .2f, .9f)
        val tilted = floatArrayOf(.3f, .1f, .85f, .22f, .7f, .92f, .12f, .78f)
        val leaning = floatArrayOf(.3f, .2f, .7f, .2f, .9f, .88f, .1f, .88f)       // taken from below
        for ((name, corners) in mapOf("upright" to upright, "tilted" to tilted, "leaning" to leaning)) for ((table, paper) in listOf(50 to 225, 110 to 230, 150 to 235)) {
            val found = Crop.find(photo(corners, table, paper), 120, 160)
            assertTrue("$name on $table: nothing", found != null)
            for (i in 0..7) assertEquals("$name on $table, $i", corners[i], found!![i], .045f)
        }
    }

    @Test fun whatIsNoBillIsLeftWhole() {
        assertNull("only a table", Crop.find(photo(null, 90, 0), 120, 160))
        assertNull("a close-up, paper to every edge", Crop.find(photo(floatArrayOf(-.1f, -.1f, 1.1f, -.1f, 1.1f, 1.1f, -.1f, 1.1f), 40, 225), 120, 160))
        val lamp = photo(null, 60, 0).also { g -> for (i in g.indices) { val x = i % 120 - 60; val y = i / 120 - 80; if (x * x + y * y < 45 * 45) g[i] = 230 } }
        assertNull("sky over a roof", Crop.find(photo(floatArrayOf(-.1f, -.1f, 1.1f, -.1f, 1.1f, .45f, -.1f, 1f), 90, 225), 120, 160))
        assertNull("something round", Crop.find(lamp, 120, 160))
    }

    @Test fun remindersWithoutTheFigures() {
        val due = Figures.dues(org.json.JSONArray("""[{"key":"id:3:2027-01-02","title":"Pay the maid","amount_paise":null,"day":"2027-01-02","from":"2026-12-30"}]"""))
        assertEquals("Pay the maid", due[0].title); assertNull(due[0].amount); assertEquals("2026-12-30", due[0].from)
    }

    @Test fun syncsAskedForTwiceAreOne() {
        var now = 100_000L
        val lost = java.io.IOException("lost")
        val one = OneSync { now }
        assertFalse(one.justNow)
        // A second ring while the first is at it: one more go, one answer, and a failure after the form came is not a failure.
        val inside = java.util.concurrent.CountDownLatch(1); val on = java.util.concurrent.CountDownLatch(1)
        val goes = java.util.concurrent.atomic.AtomicInteger()
        val said = java.util.concurrent.ConcurrentLinkedQueue<String>()
        val first = Thread { said += "${one.run { if (goes.incrementAndGet() == 1) { inside.countDown(); on.await(); null } else lost }}" }.apply { start() }
        inside.await()
        val second = Thread { said += "${one.run { throw AssertionError("a second sync ran beside the first") }}" }.apply { start() }
        while (second.state != Thread.State.WAITING) Thread.sleep(5)
        on.countDown(); first.join(5_000); second.join(5_000)
        assertEquals(2, goes.get()); assertEquals(listOf("null", "null"), said.toList())
        assertTrue(one.justNow)
        now += 5_000
        assertFalse(one.justNow)
        // Failing says so, and the next one starts afresh.
        assertSame(lost, one.run { lost }); assertFalse(one.justNow)
        assertTrue(one.run { FormPage.Near() } is FormPage.Mostly); assertTrue(one.justNow)
    }

    @Test fun updatesNeverSayLatestInSettings() {
        assertEquals("Version 0.13 is available", Update.line("0.13", "No internet connection", "2 h ago"))
        assertEquals("Couldn't check for updates", Update.line(null, "No internet connection", "2 h ago"))
        assertEquals("Last checked 2 h ago", Update.line(null, null, "2 h ago"))
        assertEquals("Check for updates", Update.line(null, null, null))
    }
}
