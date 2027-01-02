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

class AuthRequiredException(message: String = "请先登录") : RuntimeException(message)

object CinemaApi {

    private fun request(
        ctx: Context,
        path: String,
        method: String = "GET",
        jsonBody: JSONObject? = null,
        baseOverride: String? = null,
        readTimeoutMs: Int = 20000
    ): JSONObject {
        val base = (baseOverride ?: Prefs.getServerUrl(ctx)).trimEnd('/')
        val url = URL("$base$path")
        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = 10000
            readTimeout = readTimeoutMs
            setRequestProperty("Accept", "application/json")
            val authToken = Prefs.getAuthToken(ctx)
            if (authToken.isNotBlank()) {
                setRequestProperty("Authorization", "Bearer $authToken")
            }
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
            if (code == 401) {
                val detail = runCatching { JSONObject(text).optString("detail") }.getOrDefault("")
                throw AuthRequiredException(detail.ifBlank { "登录已过期，请重新登录" })
            }
            if (code !in 200..299) {
                val detail = runCatching { JSONObject(text).optString("detail") }.getOrDefault("")
                throw RuntimeException(detail.ifBlank { "HTTP $code" })
            }
            return JSONObject(text)
        } finally {
            conn.disconnect()
        }
    }

    // ---------- Auth ----------

    fun login(ctx: Context, username: String, password: String): AuthUser {
        val body = JSONObject().put("username", username).put("password", password)
        val res = request(ctx, "/api/auth/login", method = "POST", jsonBody = body)
        val token = res.optString("token")
        val uObj = res.getJSONObject("user")
        val user = parseUser(uObj)
        Prefs.saveAuthSession(ctx, user, token)
        return user
    }

    fun fetchMe(ctx: Context): AuthUser {
        val res = request(ctx, "/api/auth/me")
        val user = parseUser(res.getJSONObject("user"))
        Prefs.saveAuthSession(ctx, user, null)
        return user
    }

    fun logout(ctx: Context) {
        runCatching { request(ctx, "/api/auth/logout", method = "POST") }
        Prefs.clearAuth(ctx)
    }

    private fun parseUser(o: JSONObject): AuthUser = AuthUser(
        id = o.optInt("id"),
        username = o.optString("username"),
        displayName = o.optString("display_name", o.optString("username")),
        role = o.optString("role", "member"),
        isAdmin = o.optBoolean("is_admin", false),
        canAccessPrivate = o.optBoolean("can_access_private", false)
    )

    // ---------- Health, Libraries & Local Media ----------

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

    // ---------- Comics ----------

    fun getComicBuckets(ctx: Context): ComicBucketsResp {
        val obj = request(ctx, "/api/comics/buckets")
        val unlocked = obj.optBoolean("unlocked", false)
        fun parseArr(arr: JSONArray?): List<ComicBucket> {
            if (arr == null) return emptyList()
            val out = mutableListOf<ComicBucket>()
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                out.add(ComicBucket(o.optString("key"), o.optString("label"), o.optInt("count", 0)))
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
        if (query.isNotBlank()) sb.append("&q=${URLEncoder.encode(query.trim(), "UTF-8")}")
        if (bucketType.isNotBlank()) sb.append("&bucket_type=${URLEncoder.encode(bucketType, "UTF-8")}")
        if (bucketKey.isNotBlank()) sb.append("&bucket_key=${URLEncoder.encode(bucketKey, "UTF-8")}")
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
        request(ctx, "/api/comics/$comicId/progress", method = "POST", jsonBody = JSONObject().put("page_index", pageIndex))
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

    // ---------- Online Anime (AnimeFlow Hub) ----------

    private fun parseAnimeCard(o: JSONObject): AnimeSubjectCard {
        val score = if (o.isNull("score")) null else o.optDouble("score").takeIf { it > 0 }
        val rank = if (o.isNull("rank")) null else o.optInt("rank").takeIf { it > 0 }
        val air = o.optString("air_date")
        val eps = o.optInt("total_episodes", 0)
        val badge = when {
            o.optBoolean("followed", false) -> "♥ 已追"
            score != null -> "★ $score"
            rank != null -> "#$rank"
            else -> ""
        }
        val sub = buildList {
            if (air.isNotBlank()) add(air)
            if (eps > 0) add("共 ${eps} 集")
        }.joinToString(" · ")
        return AnimeSubjectCard(
            subjectId = o.optInt("subject_id"),
            title = o.optString("title"),
            titleCn = o.optString("title_cn"),
            originalTitle = o.optString("original_title"),
            coverUrl = o.optString("cover_url"),
            score = score,
            rank = rank,
            airDate = air,
            totalEpisodes = eps,
            followed = o.optBoolean("followed", false),
            subtitle = sub.ifBlank { o.optString("original_title") },
            badge = badge
        )
    }

    fun getAnimeCalendar(ctx: Context): List<AnimeCalendarDay> {
        val obj = request(ctx, "/api/anime/calendar", readTimeoutMs = 25000)
        val daysArr = obj.optJSONArray("days") ?: JSONArray()
        val out = mutableListOf<AnimeCalendarDay>()
        for (i in 0 until daysArr.length()) {
            val d = daysArr.getJSONObject(i)
            val arr = d.optJSONArray("items") ?: JSONArray()
            val items = mutableListOf<AnimeSubjectCard>()
            for (j in 0 until arr.length()) items.add(parseAnimeCard(arr.getJSONObject(j)))
            out.add(AnimeCalendarDay(d.optInt("weekday"), d.optString("cn"), items))
        }
        return out
    }

    fun getAnimeFollows(ctx: Context): List<AnimeSubjectCard> {
        val obj = request(ctx, "/api/anime/follows")
        val arr = obj.optJSONArray("items") ?: JSONArray()
        val out = mutableListOf<AnimeSubjectCard>()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val prog = o.optJSONObject("progress")
            val cached = o.optInt("cached_count", 0)
            val autoCache = o.optBoolean("auto_cache", false)
            val sub = if (prog != null) {
                val epS = prog.optDouble("ep_sort", 1.0)
                val epTxt = if (epS % 1.0 == 0.0) epS.toInt().toString() else epS.toString()
                "看到第 ${epTxt} 集 · ${prog.optDouble("percent", 0.0).toInt()}%"
            } else {
                "尚未观看"
            }
            val badge = when {
                cached > 0 -> "本地 ${cached}集"
                autoCache -> "⚡自动缓存"
                else -> "♥ 在追"
            }
            out.add(
                AnimeSubjectCard(
                    subjectId = o.optInt("subject_id"),
                    title = o.optString("title"),
                    titleCn = o.optString("title_cn"),
                    originalTitle = "",
                    coverUrl = o.optString("cover_url"),
                    score = null,
                    rank = null,
                    airDate = "",
                    totalEpisodes = o.optInt("total_episodes", 0),
                    followed = true,
                    subtitle = sub,
                    badge = badge,
                    progressPercent = prog?.optDouble("percent", 0.0) ?: 0.0
                )
            )
        }
        return out
    }

    fun getAnimeHistory(ctx: Context, limit: Int = 120): List<AnimeSubjectCard> {
        val obj = request(ctx, "/api/anime/history?limit=$limit")
        val arr = obj.optJSONArray("items") ?: JSONArray()
        val out = mutableListOf<AnimeSubjectCard>()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val kind = o.optString("kind", "online")
            val isPriv = o.optBoolean("is_private", false)
            val completed = o.optBoolean("completed", false)
            val pct = o.optDouble("percent", 0.0)
            val epS = o.optDouble("ep_sort", 1.0)
            val epTxt = if (epS % 1.0 == 0.0) epS.toInt().toString() else epS.toString()
            val epTitle = o.optString("ep_title")
            val watchedCount = o.optInt("watched_episodes", 1)
            val cachedCount = o.optInt("cached_count", 0)

            val badge = when {
                isPriv -> "🔒 私密"
                completed -> "✓ 已看完"
                kind == "local" -> "💾 本地"
                cachedCount > 0 -> "本地 ${cachedCount}集"
                else -> "第 ${epTxt} 集"
            }
            val sub = buildString {
                if (kind == "local" && epTitle.isNotBlank()) {
                    append(epTitle)
                } else {
                    append("第 ${epTxt} 集")
                }
                if (completed) {
                    append(" · 已看完")
                } else if (pct > 0) {
                    append(" · ${pct.toInt()}%")
                }
                if (watchedCount > 1) {
                    append(" · 共${watchedCount}集")
                }
            }
            out.add(
                AnimeSubjectCard(
                    subjectId = o.optInt("subject_id", 0),
                    title = o.optString("title"),
                    titleCn = o.optString("title"),
                    originalTitle = "",
                    coverUrl = o.optString("cover_url"),
                    score = null,
                    rank = null,
                    airDate = "",
                    totalEpisodes = 0,
                    followed = o.optBoolean("followed", false),
                    subtitle = sub,
                    badge = badge,
                    kind = kind,
                    localItemId = o.optInt("item_id", 0),
                    progressPercent = pct,
                    isPrivate = isPriv
                )
            )
        }
        return out
    }

    fun deleteAnimeHistoryItem(ctx: Context, kind: String, id: Int) {
        val path = if (kind == "local") "/api/anime/history/local/$id" else "/api/anime/history/online/$id"
        request(ctx, path, method = "DELETE")
    }

    fun clearAnimeHistory(ctx: Context) {
        request(ctx, "/api/anime/history", method = "DELETE")
    }

    fun getAnimeTrending(ctx: Context, sort: String = "heat", page: Int = 1): List<AnimeSubjectCard> {
        val obj = request(ctx, "/api/anime/trending?sort=${URLEncoder.encode(sort, "UTF-8")}&page=$page&limit=24", readTimeoutMs = 25000)
        val arr = obj.optJSONArray("items") ?: JSONArray()
        val out = mutableListOf<AnimeSubjectCard>()
        for (i in 0 until arr.length()) out.add(parseAnimeCard(arr.getJSONObject(i)))
        return out
    }

    fun searchAnimeBangumi(ctx: Context, query: String, page: Int = 1): List<AnimeSubjectCard> {
        val obj = request(ctx, "/api/anime/search?q=${URLEncoder.encode(query.trim(), "UTF-8")}&page=$page&limit=24", readTimeoutMs = 25000)
        val arr = obj.optJSONArray("items") ?: JSONArray()
        val out = mutableListOf<AnimeSubjectCard>()
        for (i in 0 until arr.length()) out.add(parseAnimeCard(arr.getJSONObject(i)))
        return out
    }

    fun searchAnimeDirectSources(ctx: Context, query: String): List<AnimeDirectSearchGroup> {
        val obj = request(ctx, "/api/anime/source-search?q=${URLEncoder.encode(query.trim(), "UTF-8")}", readTimeoutMs = 35000)
        val arr = obj.optJSONArray("results") ?: JSONArray()
        val out = mutableListOf<AnimeDirectSearchGroup>()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val iArr = o.optJSONArray("items") ?: JSONArray()
            val items = mutableListOf<Pair<String, String>>()
            for (j in 0 until iArr.length()) {
                val it = iArr.getJSONObject(j)
                items.add(it.optString("name") to it.optString("source"))
            }
            out.add(
                AnimeDirectSearchGroup(
                    sourceKey = o.optString("source_key"),
                    sourceName = o.optString("source_name"),
                    isPrivate = o.optBoolean("is_private", false),
                    items = items,
                    error = o.optString("error")
                )
            )
        }
        return out
    }

    fun getAnimeSourceChapters(ctx: Context, sourceKey: String, sourceVal: String): List<AnimeSourceRoad> {
        val path = "/api/anime/source-chapters?source_key=${URLEncoder.encode(sourceKey, "UTF-8")}&source_val=${URLEncoder.encode(sourceVal, "UTF-8")}"
        val obj = request(ctx, path, readTimeoutMs = 25000)
        return parseRoads(obj.optJSONArray("roads"))
    }

    fun getAnimeSubjectDetail(ctx: Context, subjectId: Int): AnimeSubjectDetail {
        val o = request(ctx, "/api/anime/subject/$subjectId", readTimeoutMs = 25000)
        val epsArr = o.optJSONArray("episodes") ?: JSONArray()
        val eps = mutableListOf<AnimeEpisodeInfo>()
        for (i in 0 until epsArr.length()) {
            val e = epsArr.getJSONObject(i)
            val p = e.optJSONObject("progress")
            val c = e.optJSONObject("cache")
            eps.add(
                AnimeEpisodeInfo(
                    epId = e.optInt("ep_id", 0),
                    sort = e.optDouble("sort", (i + 1).toDouble()),
                    epLabel = e.optString("ep_label", "${i + 1}"),
                    name = e.optString("name"),
                    nameCn = e.optString("name_cn"),
                    airdate = e.optString("airdate"),
                    positionSec = p?.optDouble("position_sec", 0.0) ?: 0.0,
                    durationSec = p?.optDouble("duration_sec", 0.0) ?: 0.0,
                    percent = p?.optDouble("percent", 0.0) ?: 0.0,
                    completed = p?.optBoolean("completed", false) ?: false,
                    cacheReady = c?.optBoolean("ready", false) ?: false,
                    cacheStatus = c?.optString("status", "") ?: "",
                    cacheProgressPct = c?.optDouble("progress_pct", 0.0) ?: 0.0
                )
            )
        }
        val follow = o.optJSONObject("follow")
        val tagsArr = o.optJSONArray("tags") ?: JSONArray()
        val tags = mutableListOf<String>()
        for (i in 0 until tagsArr.length()) tags.add(tagsArr.optString(i))

        return AnimeSubjectDetail(
            subjectId = o.optInt("subject_id", subjectId),
            title = o.optString("title"),
            titleCn = o.optString("title_cn"),
            originalTitle = o.optString("original_title"),
            coverUrl = o.optString("cover_url"),
            score = if (o.isNull("score")) null else o.optDouble("score").takeIf { it > 0 },
            rank = if (o.isNull("rank")) null else o.optInt("rank").takeIf { it > 0 },
            airDate = o.optString("air_date"),
            totalEpisodes = o.optInt("total_episodes", eps.size),
            summary = o.optString("summary"),
            tags = tags,
            episodes = eps,
            resumeEpSort = o.optDouble("resume_ep_sort", eps.firstOrNull()?.sort ?: 1.0),
            followed = follow?.optBoolean("followed", false) ?: false,
            autoCache = follow?.optBoolean("auto_cache", false) ?: false,
            preferredSourceKey = follow?.optString("preferred_source_key", "") ?: ""
        )
    }

    private fun parseProbedSource(s: JSONObject): AnimeProbedSource = AnimeProbedSource(
        sourceKey = s.optString("source_key"),
        sourceName = s.optString("source_name"),
        matched = s.optBoolean("matched", false),
        matchedTitle = s.optString("matched_title"),
        matchedSource = s.optString("matched_source"),
        roads = parseRoads(s.optJSONArray("roads")),
        error = s.optString("error"),
        priority = s.optInt("priority", 100)
    )

    private fun buildProbeQuery(keyword: String, includePrivate: Boolean, refresh: Boolean): String {
        val parts = mutableListOf<String>()
        if (keyword.isNotBlank()) parts.add("keyword=${URLEncoder.encode(keyword.trim(), "UTF-8")}")
        if (includePrivate) parts.add("include_private=1")
        if (refresh) parts.add("refresh=1")
        return if (parts.isEmpty()) "" else "?" + parts.joinToString("&")
    }

    fun probeAnimeSubjectSources(
        ctx: Context,
        subjectId: Int,
        keyword: String = "",
        includePrivate: Boolean = false,
        refresh: Boolean = false
    ): List<AnimeProbedSource> {
        val qs = buildProbeQuery(keyword, includePrivate, refresh)
        val o = request(ctx, "/api/anime/subject/$subjectId/sources$qs", readTimeoutMs = 35000)
        val arr = o.optJSONArray("sources") ?: JSONArray()
        val out = mutableListOf<AnimeProbedSource>()
        for (i in 0 until arr.length()) {
            out.add(parseProbedSource(arr.getJSONObject(i)))
        }
        return out
    }

    fun probeAnimeSubjectSourcesStream(
        ctx: Context,
        subjectId: Int,
        keyword: String = "",
        includePrivate: Boolean = false,
        refresh: Boolean = false,
        isCancelled: () -> Boolean = { false },
        onMeta: (Int) -> Unit = {},
        onSource: (AnimeProbedSource) -> Unit = {}
    ) {
        val qs = buildProbeQuery(keyword, includePrivate, refresh)
        val base = Prefs.getServerUrl(ctx).trimEnd('/')
        val url = URL("$base/api/anime/subject/$subjectId/sources/stream$qs")
        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 10000
            readTimeout = 30000
            setRequestProperty("Accept", "application/x-ndjson")
            val authToken = Prefs.getAuthToken(ctx)
            if (authToken.isNotBlank()) setRequestProperty("Authorization", "Bearer $authToken")
            if (Prefs.privateToken.isNotBlank()) setRequestProperty("X-Private-Token", Prefs.privateToken)
        }
        try {
            val code = conn.responseCode
            if (code == 401) throw AuthRequiredException("登录已过期，请重新登录")
            if (code !in 200..299) {
                val errStream = conn.errorStream ?: conn.inputStream
                val text = errStream?.let { BufferedReader(InputStreamReader(it, Charsets.UTF_8)).use { r -> r.readText() } } ?: ""
                val detail = runCatching { JSONObject(text).optString("detail") }.getOrDefault("")
                throw RuntimeException(detail.ifBlank { "HTTP $code" })
            }
            BufferedReader(InputStreamReader(conn.inputStream, Charsets.UTF_8)).use { reader ->
                while (!isCancelled()) {
                    val line = reader.readLine() ?: break
                    val trimmed = line.trim()
                    if (trimmed.isEmpty()) continue
                    val msg = runCatching { JSONObject(trimmed) }.getOrNull() ?: continue
                    when (msg.optString("type")) {
                        "meta" -> onMeta(msg.optInt("total", 0))
                        "source" -> {
                            val srcObj = msg.optJSONObject("source")
                            if (srcObj != null) onSource(parseProbedSource(srcObj))
                        }
                        "done" -> break
                    }
                }
            }
        } finally {
            conn.disconnect()
        }
    }

    private fun parseRoads(arr: JSONArray?): List<AnimeSourceRoad> {
        if (arr == null) return emptyList()
        val roads = mutableListOf<AnimeSourceRoad>()
        for (i in 0 until arr.length()) {
            val r = arr.getJSONObject(i)
            val eArr = r.optJSONArray("episodes") ?: JSONArray()
            val eps = mutableListOf<AnimeSourceEp>()
            for (j in 0 until eArr.length()) {
                val e = eArr.getJSONObject(j)
                eps.add(AnimeSourceEp(e.optString("name"), e.optString("url")))
            }
            if (eps.isNotEmpty()) roads.add(AnimeSourceRoad(r.optString("name", "线路 ${i + 1}"), eps))
        }
        return roads
    }

    fun resolveAnimeStream(
        ctx: Context,
        subjectId: Int?,
        epSort: Double?,
        sourceKey: String,
        episodeUrl: String,
        forceOnline: Boolean = false,
        bypassCache: Boolean = false
    ): AnimeResolvedStream {
        val body = JSONObject()
            .put("source_key", sourceKey)
            .put("episode_url", episodeUrl)
            .put("force_online", forceOnline)
            .put("bypass_cache", bypassCache)
        if (subjectId != null && subjectId > 0) body.put("subject_id", subjectId)
        if (epSort != null) body.put("ep_sort", epSort)
        val res = request(ctx, "/api/anime/resolve", method = "POST", jsonBody = body, readTimeoutMs = 30000)
        return AnimeResolvedStream(
            mode = res.optString("mode", "proxy"),
            isHls = res.optBoolean("is_hls", true),
            directUrl = res.optString("direct_url"),
            proxyUrl = res.optString("proxy_url"),
            preferProxy = res.optBoolean("prefer_proxy", true),
            sourceKey = res.optString("source_key", sourceKey)
        )
    }

    fun upsertAnimeFollow(
        ctx: Context,
        detail: AnimeSubjectDetail,
        autoCache: Boolean? = null,
        preferredSourceKey: String? = null
    ) {
        val body = JSONObject()
            .put("subject_id", detail.subjectId)
            .put("title", detail.title)
            .put("title_cn", detail.titleCn)
            .put("cover_url", detail.coverUrl)
            .put("total_episodes", detail.totalEpisodes)
            .put("status", "watching")
        if (autoCache != null) body.put("auto_cache", autoCache)
        if (preferredSourceKey != null) body.put("preferred_source_key", preferredSourceKey)
        request(ctx, "/api/anime/follows", method = "POST", jsonBody = body)
    }

    fun deleteAnimeFollow(ctx: Context, subjectId: Int) {
        request(ctx, "/api/anime/follows/$subjectId", method = "DELETE")
    }

    fun saveAnimeProgress(
        ctx: Context,
        subjectId: Int,
        epSort: Double,
        epId: Int,
        epTitle: String,
        subjectTitle: String,
        coverUrl: String,
        positionSec: Double,
        durationSec: Double,
        sourceKey: String,
        lineName: String
    ) {
        val body = JSONObject()
            .put("subject_id", subjectId)
            .put("ep_sort", epSort)
            .put("ep_id", epId)
            .put("ep_title", epTitle)
            .put("subject_title", subjectTitle)
            .put("cover_url", coverUrl)
            .put("position_sec", positionSec)
            .put("duration_sec", durationSec)
            .put("last_source_key", sourceKey)
            .put("last_line_name", lineName)
        request(ctx, "/api/anime/progress", method = "POST", jsonBody = body)
    }

    fun getAnimeEpisodeCacheStatus(
        ctx: Context,
        subjectId: Int,
        epSort: Double
    ): AnimeEpisodeCacheStatus {
        val o = request(ctx, "/api/anime/cache/episode?subject_id=$subjectId&ep_sort=$epSort", readTimeoutMs = 10000)
        return AnimeEpisodeCacheStatus(
            cached = o.optBoolean("cached", false),
            status = o.optString("status", "none"),
            progressPct = o.optDouble("progress_pct", 0.0),
            fileSize = o.optLong("file_size", 0L),
            taskId = o.optInt("task_id", 0),
            streamUrl = o.optString("stream_url", ""),
            autoCacheOnWatch = o.optBoolean("auto_cache_on_watch", true)
        )
    }

    fun enqueueAnimeCache(
        ctx: Context,
        subjectId: Int,
        subjectTitle: String,
        sourceKey: String,
        epSort: Double,
        epTitle: String,
        episodeUrl: String,
        durationSec: Double = 0.0
    ) {
        val epObj = JSONObject()
            .put("ep_sort", epSort)
            .put("ep_title", epTitle)
            .put("episode_url", episodeUrl)
            .put("duration_sec", durationSec)
        val body = JSONObject()
            .put("subject_id", subjectId)
            .put("subject_title", subjectTitle)
            .put("source_key", sourceKey)
            .put("episodes", JSONArray().put(epObj))
        request(ctx, "/api/anime/cache/enqueue", method = "POST", jsonBody = body)
    }

    // ---------- URL Builder ----------

    fun fullUrl(ctx: Context, relOrAbs: String): String {
        if (relOrAbs.isBlank()) return ""
        if (relOrAbs.startsWith("http://") || relOrAbs.startsWith("https://")) return relOrAbs
        val base = Prefs.getServerUrl(ctx)
        var joined = "$base$relOrAbs"
        val at = Prefs.getAuthToken(ctx)
        if (at.isNotBlank() && !joined.contains("at=") && !joined.contains("/api/anime/proxy/")) {
            joined += (if (joined.contains("?")) "&" else "?") + "at=" + URLEncoder.encode(at, "UTF-8")
        }
        val pt = Prefs.privateToken
        if (pt.isNotBlank() && !joined.contains("pt=") && !joined.contains("/api/anime/proxy/")) {
            joined += (if (joined.contains("?")) "&" else "?") + "pt=" + URLEncoder.encode(pt, "UTF-8")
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
