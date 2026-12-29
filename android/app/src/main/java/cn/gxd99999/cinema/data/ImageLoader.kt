package cn.gxd99999.cinema.data

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Handler
import android.os.Looper
import android.util.LruCache
import android.widget.ImageView
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.concurrent.Executors

object ImageLoader {
    private val mainHandler = Handler(Looper.getMainLooper())
    private val executor = Executors.newFixedThreadPool(4)

    private val memCache = object : LruCache<String, Bitmap>(28 * 1024 * 1024) {
        override fun sizeOf(key: String, value: Bitmap): Int = value.byteCount
    }

    fun load(ctx: Context, imageView: ImageView, relUrl: String, maxWidth: Int = 520) {
        if (relUrl.isBlank()) {
            imageView.setImageDrawable(null)
            imageView.tag = null
            return
        }
        val fullUrl = CinemaApi.fullUrl(ctx, relUrl)
        val cacheKey = "$fullUrl#$maxWidth"
        imageView.tag = cacheKey

        memCache.get(cacheKey)?.let {
            imageView.setImageBitmap(it)
            return
        }

        imageView.setImageDrawable(null)
        val appCtx = ctx.applicationContext
        executor.execute {
            val bmp = loadFromDiskOrNetwork(appCtx, fullUrl, cacheKey, maxWidth)
            if (bmp != null) {
                memCache.put(cacheKey, bmp)
                mainHandler.post {
                    if (imageView.tag == cacheKey) {
                        imageView.setImageBitmap(bmp)
                    }
                }
            }
        }
    }

    private fun loadFromDiskOrNetwork(ctx: Context, urlStr: String, key: String, maxWidth: Int): Bitmap? {
        val dir = File(ctx.cacheDir, "cinema_img").apply { mkdirs() }
        val file = File(dir, md5(key) + ".jpg")
        if (file.exists() && file.length() > 200) {
            return decodeSampled(file.readBytes(), maxWidth)
        }
        return runCatching {
            val conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
                connectTimeout = 7000
                readTimeout = 10000
                val auth = Prefs.getAuthToken(ctx)
                if (auth.isNotBlank()) {
                    setRequestProperty("Authorization", "Bearer $auth")
                }
                if (Prefs.privateToken.isNotBlank()) {
                    setRequestProperty("X-Private-Token", Prefs.privateToken)
                }
            }
            try {
                if (conn.responseCode in 200..299) {
                    val bytes = conn.inputStream.use { it.readBytes() }
                    if (bytes.size > 200) {
                        runCatching { file.writeBytes(bytes) }
                        decodeSampled(bytes, maxWidth)
                    } else null
                } else null
            } finally {
                conn.disconnect()
            }
        }.getOrNull()
    }

    private fun decodeSampled(bytes: ByteArray, maxWidth: Int): Bitmap? {
        val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)
        var sample = 1
        while (opts.outWidth / sample > maxWidth * 2) {
            sample *= 2
        }
        val decOpts = BitmapFactory.Options().apply { inSampleSize = sample }
        return BitmapFactory.decodeByteArray(bytes, 0, bytes.size, decOpts)
    }

    private fun md5(s: String): String {
        val md = MessageDigest.getInstance("MD5").digest(s.toByteArray())
        return md.joinToString("") { "%02x".format(it) }
    }
}
