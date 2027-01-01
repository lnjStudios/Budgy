package com.lnjstudios.budgy

/** What counts as "you just paid": the MacroDroid macros' filter (docs/phone-popup.md in the repo's root), unchanged. */
object Alerts {
    private val PAID = Regex(
        """(?is)^(?!.*\b(otp|requested|due|will be|mandate|failed|declined|reversed|refund|refunded|cashback|received from|paid you|sent you|nach|ecs|autopay|auto-pay)\b).*\b(debit|debited|paid|sent|spent|deducted)\b.*$"""
    )
    private val AMOUNT = Regex("""(?:rs|rs\.|inr|₹|debited by|debited for)\s{0,2}(\d[\d,]*(?:\.\d{1,2})?)""", RegexOption.IGNORE_CASE)

    fun isPayment(text: String) = PAID.matches(text)

    /** "1,500.00" -> "1500", as the form reads it. */
    fun amount(text: String): String? =
        AMOUNT.find(text)?.groupValues?.get(1)?.replace(",", "")?.replace(Regex("""\.0+$"""), "")

    /** Who was paid, as phone_form.html reads it. */
    private val SHOP = Regex("""(?<=(?:\bto|UPI/P2[AM]/\d{6,16}/)\s{0,2})(?!Cust\b)[A-Z][\w &.'@-]{1,39}?(?=\s+(?:ref|on|via|from|using)|[\r\n;/,]|\.?\s*$)""", RegexOption.IGNORE_CASE)
    fun shop(text: String): String? = SHOP.find(text)?.value?.trim()

    /** Banks send from a name (JD-SBIUPI-S), people from a number. "-P" is TRAI's mark for promotions. */
    fun fromBank(sender: String) = sender.any(Char::isLetter) && !sender.trim().endsWith("-P", ignoreCase = true)
}

/** One payment often brings two alerts, the bank's SMS and the app's notification: the second says nothing new. */
class Twins(private val window: Long = 3 * 60_000L) {
    private data class Seen(val source: String, val amount: String?, val text: String, val at: Long, var paired: Boolean = false)
    private val seen = ArrayDeque<Seen>()

    /** True when this alert is a payment not asked about yet. */
    @Synchronized
    fun isNew(source: String, text: String, now: Long): Boolean {
        seen.removeAll { now - it.at > window }
        if (seen.any { it.source == source && it.text == text }) return false   // the same notification, posted again
        val amount = Alerts.amount(text)
        // Two of one amount from the same source are two payments (a commute there and back); from two sources, one.
        val twin = seen.firstOrNull { !it.paired && it.source != source && amount != null && it.amount == amount }
        twin?.paired = true
        seen.addLast(Seen(source, amount, text, now, paired = twin != null))
        return twin == null
    }

    @Synchronized
    fun anySince(time: Long) = seen.any { it.at >= time }
}
