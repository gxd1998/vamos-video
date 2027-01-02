package cn.gxd99999.cinema.data

import android.app.UiModeManager
import android.content.Context
import android.content.pm.PackageManager
import android.content.res.Configuration

object Prefs {
    private const val FILE_NAME = "vamos_cinema_prefs"
    private const val KEY_NET_MODE = "net_mode" // lan | wan | custom
    private const val KEY_LAN_URL = "lan_url"
    private const val KEY_WAN_URL = "wan_url"
    private const val KEY_CUSTOM_URL = "custom_url"
    private const val KEY_UI_MODE = "ui_mode" // auto | phone | tv
    private const val KEY_WAN_QUALITY = "wan_quality" // 720p | 480p | 360p | original
    private const val KEY_FEED_LIBS = "feed_libs"
    private const val KEY_FEED_SHUFFLE = "feed_shuffle"
    private const val KEY_COMIC_MODE = "comic_mode"

    // Multi-user session prefs
    private const val KEY_AUTH_TOKEN = "auth_token"
    private const val KEY_AUTH_USER = "auth_user"
    private const val KEY_AUTH_DISPLAY = "auth_display"
    private const val KEY_AUTH_ADMIN = "auth_is_admin"
    private const val KEY_AUTH_CAN_PRIVATE = "auth_can_private"

    const val DEFAULT_LAN_URL = "http://100.88.90.66:8095"
    const val DEFAULT_WAN_URL = "https://video.gxd99999.cn"
    const val DEFAULT_TAILSCALE_URL = "http://100.88.90.66:8095"

    // Kept strictly in RAM: killing or restarting the app re-locks private libraries automatically.
    @Volatile
    var privateToken: String = ""

    fun isPrivateUnlocked(): Boolean = privateToken.isNotBlank()

    fun lockPrivate() {
        privateToken = ""
    }

    private fun sp(ctx: Context) = ctx.getSharedPreferences(FILE_NAME, Context.MODE_PRIVATE)

    // ---------- Multi-User Auth Session ----------

    fun getAuthToken(ctx: Context): String = sp(ctx).getString(KEY_AUTH_TOKEN, "") ?: ""

    fun getAuthUsername(ctx: Context): String = sp(ctx).getString(KEY_AUTH_USER, "") ?: ""

    fun getAuthDisplayName(ctx: Context): String {
        val d = sp(ctx).getString(KEY_AUTH_DISPLAY, "") ?: ""
        return d.ifBlank { getAuthUsername(ctx) }
    }

    fun isAdmin(ctx: Context): Boolean = sp(ctx).getBoolean(KEY_AUTH_ADMIN, false)

    fun canAccessPrivate(ctx: Context): Boolean = sp(ctx).getBoolean(KEY_AUTH_CAN_PRIVATE, false)

    fun saveAuthSession(ctx: Context, user: AuthUser, token: String? = null) {
        val ed = sp(ctx).edit()
            .putString(KEY_AUTH_USER, user.username)
            .putString(KEY_AUTH_DISPLAY, user.displayName)
            .putBoolean(KEY_AUTH_ADMIN, user.isAdmin)
            .putBoolean(KEY_AUTH_CAN_PRIVATE, user.canAccessPrivate)
        if (!token.isNullOrBlank()) {
            ed.putString(KEY_AUTH_TOKEN, token)
        }
        ed.apply()
    }

    fun clearAuth(ctx: Context) {
        lockPrivate()
        sp(ctx).edit()
            .remove(KEY_AUTH_TOKEN)
            .remove(KEY_AUTH_USER)
            .remove(KEY_AUTH_DISPLAY)
            .remove(KEY_AUTH_ADMIN)
            .remove(KEY_AUTH_CAN_PRIVATE)
            .apply()
    }

    // ---------- Network & Server URL ----------

    private fun normalize(url: String): String {
        val trimmed = url.trim().trimEnd('/')
        return if (trimmed.startsWith("http://") || trimmed.startsWith("https://")) trimmed else "http://$trimmed"
    }

    fun getNetMode(ctx: Context): String = sp(ctx).getString(KEY_NET_MODE, "lan") ?: "lan"

    fun setNetMode(ctx: Context, mode: String) {
        sp(ctx).edit().putString(KEY_NET_MODE, mode).apply()
    }

    fun getLanUrl(ctx: Context): String =
        normalize(sp(ctx).getString(KEY_LAN_URL, DEFAULT_LAN_URL) ?: DEFAULT_LAN_URL)

    fun setLanUrl(ctx: Context, url: String) {
        sp(ctx).edit().putString(KEY_LAN_URL, normalize(url)).apply()
    }

    fun getWanUrl(ctx: Context): String =
        normalize(sp(ctx).getString(KEY_WAN_URL, DEFAULT_WAN_URL) ?: DEFAULT_WAN_URL)

    fun setWanUrl(ctx: Context, url: String) {
        sp(ctx).edit().putString(KEY_WAN_URL, normalize(url)).apply()
    }

    fun resetLanWanDefaults(ctx: Context) {
        sp(ctx).edit()
            .putString(KEY_LAN_URL, DEFAULT_LAN_URL)
            .putString(KEY_WAN_URL, DEFAULT_WAN_URL)
            .apply()
    }

    fun setCustomUrl(ctx: Context, url: String) {
        sp(ctx).edit()
            .putString(KEY_CUSTOM_URL, normalize(url))
            .putString(KEY_NET_MODE, "custom")
            .apply()
    }

    fun getServerUrl(ctx: Context): String {
        return when (getNetMode(ctx)) {
            "wan" -> getWanUrl(ctx)
            "custom" -> normalize(sp(ctx).getString(KEY_CUSTOM_URL, DEFAULT_LAN_URL) ?: DEFAULT_LAN_URL)
            else -> getLanUrl(ctx)
        }
    }

    fun getNetModeLabel(ctx: Context): String {
        return when (getNetMode(ctx)) {
            "wan" -> "外网"
            "custom" -> "自定义"
            else -> "内网"
        }
    }

    fun toggleLanWan(ctx: Context): String {
        val next = if (getNetMode(ctx) == "wan") "lan" else "wan"
        setNetMode(ctx, next)
        return next
    }

    fun getUiMode(ctx: Context): String = sp(ctx).getString(KEY_UI_MODE, "auto") ?: "auto"

    fun setUiMode(ctx: Context, mode: String) {
        sp(ctx).edit().putString(KEY_UI_MODE, mode).apply()
    }

    fun getWanQuality(ctx: Context): String = sp(ctx).getString(KEY_WAN_QUALITY, "720p") ?: "720p"

    fun setWanQuality(ctx: Context, q: String) {
        sp(ctx).edit().putString(KEY_WAN_QUALITY, q).apply()
    }

    fun getDefaultPlaybackQuality(ctx: Context): String {
        return if (getNetMode(ctx) == "lan") "original" else getWanQuality(ctx)
    }

    fun qualityLabel(q: String): String = when (q.lowercase()) {
        "720p" -> "720P"
        "480p" -> "480P"
        "360p" -> "360P"
        else -> "原画"
    }

    fun getFeedLibraries(ctx: Context): Set<String> {
        val raw = sp(ctx).getString(KEY_FEED_LIBS, "") ?: ""
        return raw.split(",").map { it.trim() }.filter { it.isNotEmpty() }.toSet()
    }

    fun setFeedLibraries(ctx: Context, libs: Set<String>) {
        sp(ctx).edit().putString(KEY_FEED_LIBS, libs.sorted().joinToString(",")).apply()
    }

    fun getFeedShuffle(ctx: Context): Boolean = sp(ctx).getBoolean(KEY_FEED_SHUFFLE, true)

    fun setFeedShuffle(ctx: Context, shuffle: Boolean) {
        sp(ctx).edit().putBoolean(KEY_FEED_SHUFFLE, shuffle).apply()
    }

    fun getComicMode(ctx: Context): String = sp(ctx).getString(KEY_COMIC_MODE, "scroll") ?: "scroll"

    fun setComicMode(ctx: Context, mode: String) {
        sp(ctx).edit().putString(KEY_COMIC_MODE, mode).apply()
    }

    fun isTvMode(ctx: Context): Boolean {
        return when (getUiMode(ctx)) {
            "tv" -> true
            "phone" -> false
            else -> detectHardwareTv(ctx)
        }
    }

    fun detectHardwareTv(ctx: Context): Boolean {
        val uiMode = ctx.getSystemService(Context.UI_MODE_SERVICE) as? UiModeManager
        if (uiMode?.currentModeType == Configuration.UI_MODE_TYPE_TELEVISION) return true
        val pm = ctx.packageManager
        if (pm.hasSystemFeature(PackageManager.FEATURE_LEANBACK)) return true
        if (!pm.hasSystemFeature(PackageManager.FEATURE_TOUCHSCREEN)) return true
        return false
    }
}
