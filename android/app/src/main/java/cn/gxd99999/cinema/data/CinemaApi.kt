package cn.gxd99999.cinema.data

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

object CinemaApi {

    private fun request(
        ctx: Context,
        path: String,
        method: String = "GET",
        jsonBody: JSONObject? = null,
        baseOverride: String? = null
    ): JSONObject {
        val base = (baseOverride ?: Prefs.getServerUrl(ctx)).trimEnd('/')
        val url = URL("$base$path")
        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = 8000
            readTimeout = 15000
            setRequestProperty("Accept", "application/json")
            if (Prefs.privateToken.isNotBlank()) {
                setRequestProperty("X-Private-Token", Prefs.privateToken)
            }
            if (jsonBody != null) {
                doOutput = true
                setRequestProperty("Content-Type", "application/json; charset=utf-8")
            }
        }
        try {
            if (jsonBody != null) {
                OutputStreamWriter(conn.outputStream, Charsets.UTF_8).use {
                    it.write(jsonBody.toString())
                }
            }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else (conn.errorStream ?: conn.inputStream)
            val text = BufferedReader(InputStreamReader(stream, Charsets.UTF_8)).use { it.readText() }
            if (code !in 200..299) {
                val detail = runCatching { JSONObject(text).optString("detail") }.getOrDefault("")
                throw RuntimeException(detail.ifBlank { "HTTP $code" })
            }
            return JSONObject(text)
        } finally {
            conn.disconnect()
        }
    }

    fun checkHealth(ctx: Context, baseOverride: String? = null): Boolean {
        val obj = request(ctx, "/api/health", baseOverride = baseOverride)
        return obj.optBoolean("ok", false)
    }

    fun getLibraries(ctx: Context): Pair<Boolean, List<LibraryInfo>> {
        val obj = request(ctx, "/api/libraries")
        val unlocked = obj.optBoolean("unlocked", false)
        val arr = obj.optJSONArray("libraries") ?: JSONArray()
        val list = mutableListOf<LibraryInfo>()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            list.add(
                LibraryInfo(
                    key = o.optString("key"),
                    label = o.optString("label"),
                    kind = o.optString("kind"),
                    isPrivate = o.optBoolean("is_private", false),
                    itemCount = o.optInt("item_count", 0)
                )
            )
        }
        return unlocked to list
    }

    fun getContinueWatching(ctx: Context): List<ContinueItem> {
        val obj = request(ctx, "/api/continue?limit=12")
        val arr = obj.optJSONArray("items") ?: JSONArray()
        val list = mutableListOf<ContinueItem>()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            list.add(
                ContinueItem(
                    itemId = o.optInt("item_id"),
                    fileId = o.optInt("file_id"),
                    title = o.optString("title"),
                    episodeTitle = o.optString("episode_title"),
                    fileCount = o.optInt("file_count", 1),
                    libraryKey = o.optString("library_key"),
                    positionSec = o.optDouble("position_sec", 0.0),
                    durationSec = o.optDouble("duration_sec", 0.0),
                    percent = o.optDouble("percent", 0.0),
                    width = o.optInt("width", 0),
                    height = o.optInt("height", 0),
                    thumbUrl = o.optString("thumb_url")
                )
            )
        }
        return list
    }

    fun getItems(ctx: Context, library: String = "public", query: String = ""): List<MediaItemSummary> {
        val sb = StringBuilder("/api/items?library=${URLEncoder.encode(library, "UTF-8")}")
        if (query.isNotBlank()) {
            sb.append("&q=${URLEncoder.encode(query.trim(), "UTF-8")}")
        }
        val obj = request(ctx, sb.toString())
        val arr = obj.optJSONArray("items") ?: JSONArray()
        val list = mutableListOf<MediaItemSummary>()
        for (i in 0 until arr.length()) {
            list.add(parseSummary(arr.getJSONObject(i)))
        }
        return list
    }

    fun getItemDetail(ctx: Context, itemId: Int): MediaItemDetail {
        val o = request(ctx, "/api/items/$itemId")
        val summary = parseSummary(o)
        val resumeFileId = o.optInt("resume_file_id", 0)
        val filesArr = o.optJSONArray("files") ?: JSONArray()
        val files = mutableListOf<MediaFileInfo>()
        for (i in 0 until filesArr.length()) {
            val f = filesArr.getJSONObject(i)
            val prog = f.optJSONObject("progress")
            val audioArr = f.optJSONArray("audio_tracks") ?: JSONArray()
            val audios = mutableListOf<AudioTrackInfo>()
            for (aIdx in 0 until audioArr.length()) {
                val a = audioArr.getJSONObject(aIdx)
                audios.add(
                    AudioTrackInfo(
                        index = a.optInt("index"),
                        order = a.optInt("order"),
                        codec = a.optString("codec"),
                        channels = a.optInt("channels"),
                        language = a.optString("language"),
                        label = a.optString("label")
                    )
                )
            }
            val subArr = f.optJSONArray("subtitles") ?: JSONArray()
            val subs = mutableListOf<SubtitleTrackInfo>()
            for (sIdx in 0 until subArr.length()) {
                val s = subArr.getJSONObject(sIdx)
                subs.add(
                    SubtitleTrackInfo(
                        key = s.optString("key"),
                        source = s.optString("source"),
                        isText = s.optBoolean("is_text", false),
                        language = s.optString("language"),
                        label = s.optString("label"),
                        vttUrl = s.optString("vtt_url"),
                        rawUrl = s.optString("raw_url")
                    )
                )
            }
            files.add(
                MediaFileInfo(
                    id = f.optInt("id"),
                    itemId = f.optInt("item_id"),
                    fileName = f.optString("file_name"),
                    episodeTitle = f.optString("episode_title"),
                    seasonNum = f.optInt("season_num", 1),
                    episodeNum = f.optInt("episode_num", 1),
                    fileSize = f.optLong("file_size", 0L),
                    duration = f.optDouble("duration", 0.0),
                    width = f.optInt("width", 0),
                    height = f.optInt("height", 0),
                    videoCodec = f.optString("video_codec"),
                    audioCodec = f.optString("audio_codec"),
                    streamUrl = f.optString("stream_url"),
                    thumbUrl = f.optString("thumb_url"),
                    positionSec = prog?.optDouble("position_sec", 0.0) ?: 0.0,
                    percent = prog?.optDouble("percent", 0.0) ?: 0.0,
                    completed = prog?.optBoolean("completed", false) ?: false,
                    audioTracks = audios,
                    subtitles = subs
                )
            )
        }
        return MediaItemDetail(summary, if (resumeFileId > 0) resumeFileId else (files.firstOrNull()?.id ?: 0), files)
    }

    fun getFeed(ctx: Context, libraries: Set<String>, shuffle: Boolean): List<FeedEntry> {
        val sb = StringBuilder("/api/feed?shuffle=$shuffle&limit=150")
        if (libraries.isNotEmpty()) {
            sb.append("&libraries=${URLEncoder.encode(libraries.joinToString(","), "UTF-8")}")
        }
        val obj = request(ctx, sb.toString())
        val arr = obj.optJSONArray("items") ?: JSONArray()
        val list = mutableListOf<FeedEntry>()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val audioArr = o.optJSONArray("audio_tracks") ?: JSONArray()
            val audios = mutableListOf<AudioTrackInfo>()
            for (aIdx in 0 until audioArr.length()) {
                val a = audioArr.getJSONObject(aIdx)
                audios.add(
                    AudioTrackInfo(
                        index = a.optInt("index"),
                        order = a.optInt("order"),
                        codec = a.optString("codec"),
                        channels = a.optInt("channels"),
                        language = a.optString("language"),
                        label = a.optString("label")
                    )
                )
            }
            val subArr = o.optJSONArray("subtitles") ?: JSONArray()
            val subs = mutableListOf<SubtitleTrackInfo>()
            for (sIdx in 0 until subArr.length()) {
                val s = subArr.getJSONObject(sIdx)
                subs.add(
                    SubtitleTrackInfo(
                        key = s.optString("key"),
                        source = s.optString("source"),
                        isText = s.optBoolean("is_text", false),
                        language = s.optString("language"),
                        label = s.optString("label"),
                        vttUrl = s.optString("vtt_url"),
                        rawUrl = s.optString("raw_url")
                    )
                )
            }
            list.add(
                FeedEntry(
                    itemId = o.optInt("item_id"),
                    fileId = o.optInt("file_id"),
                    title = o.optString("title"),
                    episodeTitle = o.optString("episode_title"),
                    fileCount = o.optInt("file_count", 1),
                    libraryKey = o.optString("library_key"),
                    libraryLabel = o.optString("library_label"),
                    isPrivate = o.optBoolean("is_private", false),
                    duration = o.optDouble("duration", 0.0),
                    width = o.optInt("width", 0),
                    height = o.optInt("height", 0),
                    videoCodec = o.optString("video_codec"),
                    streamUrl = o.optString("stream_url"),
                    thumbUrl = o.optString("thumb_url"),
                    audioTracks = audios,
                    subtitles = subs
                )
            )
        }
        return list
    }

    fun unlockPrivate(ctx: Context, pin: String): String {
        val res = request(ctx, "/api/private/unlock", method = "POST", jsonBody = JSONObject().put("pin", pin))
        val token = res.optString("token")
        if (token.isNotBlank()) Prefs.privateToken = token
        return token
    }

    fun saveProgress(ctx: Context, fileId: Int, positionSec: Double, durationSec: Double) {
        val body = JSONObject()
            .put("file_id", fileId)
            .put("position_sec", positionSec)
            .put("duration_sec", durationSec)
        request(ctx, "/api/progress", method = "POST", jsonBody = body)
    }

    fun triggerScan(ctx: Context) {
        request(ctx, "/api/scan", method = "POST")
    }

    fun getComicBuckets(ctx: Context): ComicBucketsResp {
        val obj = request(ctx, "/api/comics/buckets")
        val unlocked = obj.optBoolean("unlocked", false)
        fun parseArr(arr: JSONArray?): List<ComicBucket> {
            if (arr == null) return emptyList()
            val out = mutableListOf<ComicBucket>()
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                out.add(
                    ComicBucket(
                        key = o.optString("key"),
                        label = o.optString("label"),
                        count = o.optInt("count", 0)
                    )
                )
            }
            return out
        }
        return ComicBucketsResp(
            unlocked = unlocked,
            days = parseArr(obj.optJSONArray("days")),
            years = parseArr(obj.optJSONArray("years")),
            otherCount = obj.optInt("other_count", 0),
            totalCount = obj.optInt("total_count", 0)
        )
    }

    fun getComics(
        ctx: Context,
        query: String = "",
        sort: String = "rank",
        bucketType: String = "",
        bucketKey: String = "",
        page: Int = 1,
        pageSize: Int = 20
    ): ComicPageResp {
        val sb = StringBuilder("/api/comics?sort=${URLEncoder.encode(sort, "UTF-8")}&page=$page&page_size=$pageSize")
        if (query.isNotBlank()) {
            sb.append("&q=${URLEncoder.encode(query.trim(), "UTF-8")}")
        }
        if (bucketType.isNotBlank()) {
            sb.append("&bucket_type=${URLEncoder.encode(bucketType, "UTF-8")}")
        }
        if (bucketKey.isNotBlank()) {
            sb.append("&bucket_key=${URLEncoder.encode(bucketKey, "UTF-8")}")
        }
        val obj = request(ctx, sb.toString())
        val unlocked = obj.optBoolean("unlocked", false)
        val arr = obj.optJSONArray("items") ?: JSONArray()
        val list = mutableListOf<ComicItem>()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            list.add(
                ComicItem(
                    id = o.optInt("id"),
                    title = o.optString("title"),
                    rankOrder = if (o.isNull("rank_order")) null else o.optInt("rank_order"),
                    sourceType = o.optString("source_type"),
                    isPrivate = o.optBoolean("is_private", false),
                    isCollection = o.optBoolean("is_collection", false),
                    chapterCount = o.optInt("chapter_count", 1),
                    pageCount = o.optInt("page_count", 0),
                    fileSize = o.optLong("file_size", 0L),
                    pageIndex = o.optInt("page_index", 0),
                    percent = o.optDouble("percent", 0.0),
                    lastReadAt = o.optLong("last_read_at", 0L),
                    lastChapterIndex = o.optInt("last_chapter_index", -1),
                    coverUrl = o.optString("cover_url")
                )
            )
        }
        return ComicPageResp(
            unlocked = unlocked,
            page = obj.optInt("page", page).coerceAtLeast(1),
            pageSize = obj.optInt("page_size", pageSize),
            total = obj.optInt("total", list.size),
            totalPages = obj.optInt("total_pages", 1).coerceAtLeast(1),
            items = list
        )
    }

    fun saveComicProgress(ctx: Context, comicId: Int, pageIndex: Int) {
        request(
            ctx,
            "/api/comics/$comicId/progress",
            method = "POST",
            jsonBody = JSONObject().put("page_index", pageIndex)
        )
    }

    fun getComicChapters(ctx: Context, comicId: Int): ComicChaptersResp {
        val obj = request(ctx, "/api/comics/$comicId/chapters")
        val arr = obj.optJSONArray("chapters") ?: JSONArray()
        val list = mutableListOf<ComicChapterItem>()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            list.add(
                ComicChapterItem(
                    id = o.optInt("id"),
                    chapterIndex = o.optInt("chapter_index", i),
                    title = o.optString("title"),
                    sourceType = o.optString("source_type"),
                    pageCount = o.optInt("page_count", 0),
                    fileSize = o.optLong("file_size", 0L),
                    pageIndex = o.optInt("page_index", 0),
                    percent = o.optDouble("percent", 0.0),
                    lastReadAt = o.optLong("last_read_at", 0L),
                    coverUrl = o.optString("cover_url")
                )
            )
        }
        return ComicChaptersResp(
            id = obj.optInt("id", comicId),
            title = obj.optString("title"),
            chapterCount = obj.optInt("chapter_count", list.size),
            pageCount = obj.optInt("page_count", 0),
            coverUrl = obj.optString("cover_url"),
            resumeChapterId = obj.optInt("resume_chapter_id", list.firstOrNull()?.id ?: 0),
            chapters = list
        )
    }

    fun saveComicChapterProgress(ctx: Context, comicId: Int, chapterId: Int, pageIndex: Int) {
        request(
            ctx,
            "/api/comics/$comicId/chapters/$chapterId/progress",
            method = "POST",
            jsonBody = JSONObject().put("page_index", pageIndex)
        )
    }

    fun getLiveChannels(ctx: Context): List<LiveChannel> {
        val obj = request(ctx, "/api/live/channels")
        val arr = obj.optJSONArray("channels") ?: JSONArray()
        val list = mutableListOf<LiveChannel>()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val sArr = o.optJSONArray("sources") ?: JSONArray()
            val sources = mutableListOf<String>()
            for (j in 0 until sArr.length()) {
                val u = sArr.optString(j)
                if (u.isNotBlank()) sources.add(u)
            }
            list.add(
                LiveChannel(
                    id = o.optInt("id"),
                    tvgId = o.optString("tvg_id"),
                    name = o.optString("name"),
                    group = o.optString("group"),
                    logo = o.optString("logo"),
                    sources = sources
                )
            )
        }
        return list
    }

    fun fullUrl(ctx: Context, relOrAbs: String): String {
        if (relOrAbs.isBlank()) return ""
        if (relOrAbs.startsWith("http://") || relOrAbs.startsWith("https://")) return relOrAbs
        val base = Prefs.getServerUrl(ctx)
        val joined = "$base$relOrAbs"
        val pt = Prefs.privateToken
        if (pt.isNotBlank() && !joined.contains("pt=")) {
            return joined + (if (joined.contains("?")) "&" else "?") + "pt=" + URLEncoder.encode(pt, "UTF-8")
        }
        return joined
    }

    private fun parseSummary(o: JSONObject): MediaItemSummary {
        val prog = o.optJSONObject("progress")
        return MediaItemSummary(
            id = o.optInt("id"),
            libraryKey = o.optString("library_key"),
            libraryLabel = o.optString("library_label"),
            kind = o.optString("kind"),
            isPrivate = o.optBoolean("is_private", false),
            title = o.optString("title"),
            year = if (o.isNull("year")) null else o.optInt("year"),
            overview = o.optString("overview"),
            rating = if (o.isNull("rating")) null else o.optDouble("rating"),
            coverAspect = o.optString("cover_aspect", "wide"),
            coverUrl = o.optString("cover_url"),
            backdropUrl = o.optString("backdrop_url"),
            fileCount = o.optInt("file_count", 1),
            totalDuration = o.optDouble("total_duration", 0.0),
            progressPercent = prog?.optDouble("percent", 0.0) ?: 0.0,
            progressCompleted = prog?.optBoolean("completed", false) ?: false
        )
    }
}
