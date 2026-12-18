package cn.gxd99999.cinema.ui

object TimeFmt {
    fun formatSec(sec: Double): String {
        val total = sec.toLong().coerceAtLeast(0L)
        val h = total / 3600
        val m = (total % 3600) / 60
        val s = total % 60
        return if (h > 0) "%d:%02d:%02d".format(h, m, s) else "%02d:%02d".format(m, s)
    }

    fun formatMs(ms: Long): String = formatSec(ms / 1000.0)

    fun resolution(w: Int, h: Int): String {
        if (h <= 0) return ""
        return when {
            h >= 2000 || w >= 3800 -> "4K"
            h >= 1000 || w >= 1900 -> "1080P"
            h >= 700 -> "720P"
            else -> "${h}P"
        }
    }

    fun bytes(size: Long): String {
        if (size <= 0) return ""
        val gb = size / (1024.0 * 1024.0 * 1024.0)
        return if (gb >= 1.0) "%.2f GB".format(gb) else "%d MB".format(size / (1024 * 1024))
    }
}
