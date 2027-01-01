package com.lnjstudios.budgy

import java.math.BigDecimal

/** The money in words the phone heard: only a stand-in until the laptop has listened, so a simple sum. */
object Heard {
    private const val MONEY = """₹|rs\b\.?|inr\b|rupees?\b|rupaye?\b|rupya\b|bucks\b|taka\b|रुपये|रुपए|रुपया|रु\b|টাকা"""
    private val TIMES = mapOf("k" to 1_000, "thousand" to 1_000, "hazar" to 1_000, "hazaar" to 1_000, "हज़ार" to 1_000, "हजार" to 1_000, "হাজার" to 1_000,
        "hundred" to 100, "sau" to 100, "सौ" to 100, "শো" to 100, "lakh" to 100_000, "लाख" to 100_000, "লাখ" to 100_000)
    /** A number with one of these after it is not money. */
    private const val OTHER = """am\b|pm\b|a\.m|p\.m|o'?clock|baje|बजे|টায়|kgs?\b|kilos?\b|g\b|gms?\b|grams?\b|l\b|ml\b|lit(?:re|er)s?\b|kms?\b|min(?:ute)?s?\b|hours?\b|days?\b|people\b|persons?\b|plates?\b|pieces?\b|pcs\b|cups?\b|st\b|nd\b|rd\b|th\b|%|:\d"""
    private val NUMBER = Regex("""(?:($MONEY)\s*)?(?<![\d.:])(\d[\d,]*(?:\.\d{1,2})?)(?:\s*(${TIMES.keys.joinToString("|")})(?!\p{L}))?(?:\s*(?:($MONEY)|($OTHER)))?""", RegexOption.IGNORE_CASE)

    fun amount(words: String): String? {
        val text = words.map { c -> if (c.isDigit()) '0' + Character.digit(c, 10) else c }.joinToString("")
        val found = NUMBER.findAll(text).mapNotNull { m ->
            val (before, number, times, after, other) = m.destructured
            val said = before.isNotEmpty() || after.isNotEmpty()
            if (other.isNotEmpty() && before.isEmpty()) null
            else (number.replace(",", "").toBigDecimalOrNull() ?: return@mapNotNull null) * BigDecimal(TIMES[times.lowercase()] ?: 1) to said
        }.toList()
        // "2 chai 40": the 2 is not money, unless nothing larger was said.
        val sure = found.filter { (n, said) -> said || n >= BigDecimal.TEN }
        val sum = sure.ifEmpty { found }.fold(BigDecimal.ZERO) { a, (n, _) -> a + n }
        return if (sum.signum() > 0 && sum < BigDecimal(1_000_000_000)) sum.stripTrailingZeros().let { if (it.scale() > 0) it.setScale(2) else it.setScale(0) }.toPlainString() else null
    }
}
