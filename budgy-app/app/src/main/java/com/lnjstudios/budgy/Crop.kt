package com.lnjstudios.budgy

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.Paint
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.roundToInt

/** Finds the bill in a photo and lays it flat. No model: paper is the large bright four-sided thing. Corners are clockwise from
 *  the top left, x then y, 0 to 1 of the picture. */
object Crop {
    private const val SIDE = 160          // the long side it is looked for at

    fun find(photo: Bitmap): FloatArray? {
        val scale = SIDE.toFloat() / maxOf(photo.width, photo.height)
        val w = (photo.width * scale).roundToInt().coerceAtLeast(1); val h = (photo.height * scale).roundToInt().coerceAtLeast(1)
        val small = Bitmap.createScaledBitmap(photo, w, h, true)
        val grey = IntArray(w * h).also { small.getPixels(it, 0, w, 0, 0, w, h) }
        // Strong colours are made darker: paper has none, grass and a painted wall do.
        for (i in grey.indices) grey[i].let { c ->
            val r = Color.red(c); val g = Color.green(c); val b = Color.blue(c)
            grey[i] = ((r * 3 + g * 6 + b) / 10 - maxOf(0, maxOf(r, g, b) - minOf(r, g, b) - 50)).coerceAtLeast(0)
        }
        if (small !== photo) small.recycle()
        return find(grey, w, h)
    }

    /** In a grey picture, 0 to 255. Null when nothing in it looks like a sheet of paper. */
    fun find(grey: IntArray, w: Int, h: Int): FloatArray? {
        val soft = blur(grey, w, h)
        val from = otsu(soft)
        // A pale table splits from the paper only at a brighter level than the photo's own middle.
        return (0..3).mapNotNull { step -> sheet(soft, w, h, from + (250 - from) * step / 5) }.maxByOrNull { it.second }?.first
    }

    /** The paper above this brightness, and how much like paper it looks (0 to 1). */
    private fun sheet(grey: IntArray, w: Int, h: Int, level: Int): Pair<FloatArray, Float>? {
        val part = largest(BooleanArray(w * h) { grey[it] > level }, w, h)
        if (part.size < w * h / 10) return null
        val hull = hull(part, w)
        val quad = quad(hull) ?: return null
        val area = area(quad)
        val all = (w - 1f) * (h - 1f)
        if (area < all * 0.12f || area > all * 0.96f) return null
        val sides = (0..3).map { i -> hypot(quad[i].x - quad[(i + 1) % 4].x, quad[i].y - quad[(i + 1) % 4].y) }
        if (sides.min() < minOf(w, h) * 0.15f) return null
        // Corners of a sheet stay near square even from a slant, and most of its sides are in the picture.
        if ((0..3).any { i -> val a = quad[(i + 3) % 4]; val b = quad[i]; val c = quad[(i + 1) % 4]; abs((a.x - b.x) * (c.x - b.x) + (a.y - b.y) * (c.y - b.y)) > 0.5f * hypot(a.x - b.x, a.y - b.y) * hypot(c.x - b.x, c.y - b.y) }) return null
        fun cut(a: P, b: P) = (a.x < 2 && b.x < 2) || (a.y < 2 && b.y < 2) || (a.x > w - 3 && b.x > w - 3) || (a.y > h - 3 && b.y > h - 3)
        if ((0..3).count { cut(quad[it], quad[(it + 1) % 4]) } > 1) return null
        val straight = area / area(hull)           // four straight sides leave nothing of its outline over
        val full = part.size / area(hull)          // and the inside is paper too (print makes holes)
        if (straight < 0.86f || full < 0.7f) return null
        // Stands out from what is around it, or it is only the lighter half of a table.
        val inside = BooleanArray(w * h).also { b -> part.forEach { b[it] = true } }
        val edge = edgeStep(grey, w, h, inside)
        if (edge < 14) return null
        return order(wider(quad)).flatMap { listOf((it.x / (w - 1)).coerceIn(0f, 1f), (it.y / (h - 1)).coerceIn(0f, 1f)) }.toFloatArray() to straight * minOf(1f, full + 0.1f)
    }

    /** Flattened to an upright rectangle as large as it was in the photo. */
    fun flat(photo: Bitmap, quad: FloatArray): Bitmap {
        val p = FloatArray(8) { quad[it] * if (it % 2 == 0) photo.width else photo.height }
        fun side(a: Int, b: Int) = hypot(p[a * 2] - p[b * 2], p[a * 2 + 1] - p[b * 2 + 1])
        val w = maxOf(side(0, 1), side(3, 2)).roundToInt().coerceAtLeast(1); val h = maxOf(side(0, 3), side(1, 2)).roundToInt().coerceAtLeast(1)
        val to = floatArrayOf(0f, 0f, w.toFloat(), 0f, w.toFloat(), h.toFloat(), 0f, h.toFloat())
        val matrix = Matrix().apply { setPolyToPoly(p, 0, to, 0, 4) }
        return Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).also { Canvas(it).drawBitmap(photo, matrix, Paint(Paint.FILTER_BITMAP_FLAG or Paint.ANTI_ALIAS_FLAG)) }
    }

    // ---------- how ----------

    class P(val x: Float, val y: Float)

    private fun blur(grey: IntArray, w: Int, h: Int): IntArray {
        val out = IntArray(grey.size)
        for (y in 0 until h) for (x in 0 until w) {
            var sum = 0; var n = 0
            for (dy in -2..2) for (dx in -2..2) { val a = x + dx; val b = y + dy; if (a in 0 until w && b in 0 until h) { sum += grey[b * w + a]; n++ } }
            out[y * w + x] = sum / n
        }
        return out
    }

    /** The brightness that best parts the picture into dark and light. */
    private fun otsu(grey: IntArray): Int {
        val many = IntArray(256); grey.forEach { many[it]++ }
        val sum = grey.sumOf { it.toLong() }.toDouble()
        var below = 0; var sumBelow = 0.0; var best = 127; var most = -1.0
        for (level in 0..254) {
            below += many[level]; sumBelow += level.toDouble() * many[level]
            val above = grey.size - below
            if (below == 0 || above == 0) continue
            val apart = sumBelow / below - (sum - sumBelow) / above
            val worth = below.toDouble() * above * apart * apart
            if (worth > most) { most = worth; best = level }
        }
        return best
    }

    /** The places of the largest joined-up patch. */
    private fun largest(on: BooleanArray, w: Int, h: Int): IntArray {
        val queue = IntArray(on.size); var best = IntArray(0)
        for (start in on.indices) {
            if (!on[start]) continue
            var head = 0; var tail = 0
            queue[tail++] = start; on[start] = false
            while (head < tail) {
                val i = queue[head++]; val x = i % w; val y = i / w
                if (x > 0 && on[i - 1]) { on[i - 1] = false; queue[tail++] = i - 1 }
                if (x < w - 1 && on[i + 1]) { on[i + 1] = false; queue[tail++] = i + 1 }
                if (y > 0 && on[i - w]) { on[i - w] = false; queue[tail++] = i - w }
                if (y < h - 1 && on[i + w]) { on[i + w] = false; queue[tail++] = i + w }
            }
            if (tail > best.size) best = queue.copyOf(tail)
        }
        return best
    }

    /** What a string pulled tight around it would touch. */
    private fun hull(part: IntArray, w: Int): List<P> {
        val ends = HashMap<Int, IntArray>()     // only each row's two ends can be on it
        part.forEach { i -> val x = i % w; ends.getOrPut(i / w) { intArrayOf(x, x) }.let { if (x < it[0]) it[0] = x; if (x > it[1]) it[1] = x } }
        val points = ends.flatMap { (y, e) -> e.distinct().map { P(it.toFloat(), y.toFloat()) } }.sortedWith(compareBy({ it.x }, { it.y }))
        fun half(from: List<P>): List<P> { val out = ArrayList<P>(); for (p in from) { while (out.size > 1 && turn(out[out.size - 2], out.last(), p) <= 0) out.removeAt(out.size - 1); out.add(p) }; return out.dropLast(1) }
        return half(points) + half(points.reversed())
    }

    /** The four of its points that hold the most of it. */
    private fun quad(hull: List<P>): List<P>? {
        var left = hull
        while (left.size > 28) {        // drop the ones that hardly matter: fast enough for a live picture
            val worst = left.indices.minByOrNull { i -> abs(turn(left[(i + left.size - 1) % left.size], left[i], left[(i + 1) % left.size])) }!!
            left = left.filterIndexed { i, _ -> i != worst }
        }
        var best: List<P>? = null; var most = 0f
        for (a in left.indices) for (b in a + 1 until left.size) for (c in b + 1 until left.size) for (d in c + 1 until left.size) {
            val size = abs((left[c].x - left[a].x) * (left[d].y - left[b].y) - (left[d].x - left[b].x) * (left[c].y - left[a].y)) / 2
            if (size > most) { most = size; best = listOf(left[a], left[b], left[c], left[d]) }
        }
        return best
    }

    /** A little larger: the blur eats its rim, and a sliver of table is better than a lost figure. */
    private fun wider(quad: List<P>) = quad.indices.map { i ->
        val p = quad[i]
        fun off(q: P) = hypot(p.x - q.x, p.y - q.y).let { P((p.x - q.x) / it * 1.6f, (p.y - q.y) / it * 1.6f) }
        val a = off(quad[(i + 1) % 4]); val b = off(quad[(i + 3) % 4])
        P(p.x + a.x + b.x, p.y + a.y + b.y)
    }

    private fun turn(a: P, b: P, c: P) = (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)
    private fun area(p: List<P>) = abs(p.indices.sumOf { i -> val q = p[(i + 1) % p.size]; (p[i].x * q.y - q.x * p[i].y).toDouble() }.toFloat()) / 2

    /** How much darker it gets a few steps outside it. */
    private fun edgeStep(grey: IntArray, w: Int, h: Int, inside: BooleanArray): Int {
        var sum = 0; var n = 0
        for (y in 4 until h - 4) for (x in 4 until w - 4) {
            val i = y * w + x
            if (!inside[i]) continue
            for (step in intArrayOf(-1, 1, -w, w)) if (!inside[i + step]) { sum += grey[i - step * 3] - grey[i + step * 3]; n++ }
        }
        return if (n == 0) 0 else sum / n
    }

    /** Clockwise, from the one nearest the top left. */
    private fun order(quad: List<P>): List<P> {
        val round = if ((0..3).sumOf { i -> val q = quad[(i + 1) % 4]; (quad[i].x * q.y - q.x * quad[i].y).toDouble() } > 0) quad else quad.reversed()
        val first = round.indices.minByOrNull { round[it].x + round[it].y }!!
        return List(4) { round[(first + it) % 4] }
    }
}
