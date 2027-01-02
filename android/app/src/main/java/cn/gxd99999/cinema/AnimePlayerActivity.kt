package cn.gxd99999.cinema

import android.app.AlertDialog
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.KeyEvent
import android.view.View
import android.widget.ProgressBar
import android.widget.SeekBar
import android.widget.TextView
import android.widget.Toast
import androidx.annotation.OptIn
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.PlaybackParameters
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.ui.PlayerView
import cn.gxd99999.cinema.data.AnimeEpisodeInfo
import cn.gxd99999.cinema.data.AnimeProbedSource
import cn.gxd99999.cinema.data.AnimeResolvedStream
import cn.gxd99999.cinema.data.CinemaApi
import cn.gxd99999.cinema.data.Prefs
import cn.gxd99999.cinema.ui.TimeFmt
import java.util.concurrent.Executors
import kotlin.math.abs
import kotlin.math.roundToInt

object AnimePlaySession {
    var subjectId: Int = 0
    var subjectTitle: String = ""
    var coverUrl: String = ""
    var episodes: List<AnimeEpisodeInfo> = emptyList()
    var initialIndex: Int = 0
    var probedSources: List<AnimeProbedSource> = emptyList()
    var sourceKey: String = ""
    var roadIdx: Int = 0

    fun set(
        subjectId: Int,
        subjectTitle: String,
        coverUrl: String,
        episodes: List<AnimeEpisodeInfo>,
        initialIndex: Int,
        probedSources: List<AnimeProbedSource>,
        sourceKey: String,
        roadIdx: Int
    ) {
        this.subjectId = subjectId
        this.subjectTitle = subjectTitle
        this.coverUrl = coverUrl
        this.episodes = episodes
        this.initialIndex = initialIndex
        this.probedSources = probedSources
        this.sourceKey = sourceKey
        this.roadIdx = roadIdx
    }
}

@OptIn(UnstableApi::class)
class AnimePlayerActivity : AppCompatActivity() {

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    private var player: ExoPlayer? = null
    private lateinit var playerView: PlayerView
    private lateinit var loadingBox: View
    private lateinit var tvStatus: TextView
    private lateinit var hud: View
    private lateinit var tvTitle: TextView
    private lateinit var tvSub: TextView
    private lateinit var tvModeBadge: TextView
    private lateinit var btnCache: TextView
    private lateinit var btnPlay: TextView
    private lateinit var btnPrev: TextView
    private lateinit var btnNext: TextView
    private lateinit var btnSpeed: TextView
    private lateinit var seekBar: SeekBar
    private lateinit var cacheProgressBar: ProgressBar
    private lateinit var tvPos: TextView
    private lateinit var tvDur: TextView

    private var currentIdx: Int = 0
    private var activeSourceKey: String = ""
    private var activeRoadIdx: Int = 0
    private var currentSpeed: Float = 1.0f
    private var hudVisible: Boolean = true
    private var userSeeking: Boolean = false
    private var lastSavedAt: Long = 0L
    private var resolveSerial: Int = 0

    private var resolvedStream: AnimeResolvedStream? = null
    private var usingProxy: Boolean = false
    private var manualForceOnline: Boolean = false
    private var pendingResumeMs: Long = 0L

    // Server watch-cache state (blue bar beneath seekbar)
    private var autoCacheOnWatch: Boolean = true
    private var serverCacheStatus: String = "none"
    private var serverCachePct: Double = 0.0
    private var serverCacheTaskId: Int = 0
    private var serverCacheStreamUrl: String = ""
    private var watchedPlayMs: Long = 0L
    private var lastTickWallMs: Long = 0L
    private var autoCacheTriggered: Boolean = false
    private var cachePollingActive: Boolean = false

    private val hideHudRunnable = Runnable { setHudVisible(false) }
    private val cachePollRunnable = object : Runnable {
        override fun run() {
            if (!cachePollingActive || isFinishing) return
            fetchEpisodeCacheStatus(resolveSerial)
            main.postDelayed(this, 2500L)
        }
    }
    private val tickRunnable = object : Runnable {
        override fun run() {
            updateProgressUi()
            main.postDelayed(this, 500)
        }
    }

    private fun currentEp(): AnimeEpisodeInfo? = AnimePlaySession.episodes.getOrNull(currentIdx)
    private fun matchedSources(): List<AnimeProbedSource> =
        AnimePlaySession.probedSources.filter { it.matched && it.roads.isNotEmpty() }

    private fun activeSource(): AnimeProbedSource? =
        matchedSources().find { it.sourceKey == activeSourceKey } ?: matchedSources().firstOrNull()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_anime_player)
        enterImmersive()

        if (AnimePlaySession.episodes.isEmpty()) {
            finish()
            return
        }
        currentIdx = AnimePlaySession.initialIndex.coerceIn(0, AnimePlaySession.episodes.lastIndex)
        activeSourceKey = AnimePlaySession.sourceKey
        activeRoadIdx = AnimePlaySession.roadIdx

        playerView = findViewById(R.id.ap_player_view)
        loadingBox = findViewById(R.id.ap_loading_box)
        tvStatus = findViewById(R.id.ap_status_txt)
        hud = findViewById(R.id.ap_hud)
        tvTitle = findViewById(R.id.ap_title)
        tvSub = findViewById(R.id.ap_subtitle)
        tvModeBadge = findViewById(R.id.ap_mode_badge)
        btnCache = findViewById(R.id.ap_btn_cache)
        btnPlay = findViewById(R.id.ap_btn_play)
        btnPrev = findViewById(R.id.ap_btn_prev)
        btnNext = findViewById(R.id.ap_btn_next)
        btnSpeed = findViewById(R.id.ap_btn_speed)
        seekBar = findViewById(R.id.ap_seek)
        cacheProgressBar = findViewById(R.id.ap_cache_progress)
        tvPos = findViewById(R.id.ap_pos)
        tvDur = findViewById(R.id.ap_dur)

        bindControls()
        initExo()
        resolveAndPlay()
    }

    private fun enterImmersive() {
        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowInsetsControllerCompat(window, window.decorView).apply {
            hide(WindowInsetsCompat.Type.systemBars())
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        }
    }

    private fun initExo() {
        val headers = mutableMapOf<String, String>()
        val authToken = Prefs.getAuthToken(this)
        if (authToken.isNotBlank()) headers["Authorization"] = "Bearer $authToken"
        if (Prefs.privateToken.isNotBlank()) headers["X-Private-Token"] = Prefs.privateToken

        val dsFactory = DefaultHttpDataSource.Factory()
            .setConnectTimeoutMs(15_000)
            .setReadTimeoutMs(45_000)
            .setAllowCrossProtocolRedirects(true)
            .setDefaultRequestProperties(headers)

        val renderers = DefaultRenderersFactory(this)
            .setExtensionRendererMode(DefaultRenderersFactory.EXTENSION_RENDERER_MODE_ON)

        val exo = ExoPlayer.Builder(this, renderers)
            .setMediaSourceFactory(DefaultMediaSourceFactory(dsFactory))
            .build()

        exo.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(state: Int) {
                if (state == Player.STATE_READY) {
                    loadingBox.visibility = View.GONE
                    if (pendingResumeMs > 5000L) {
                        val dur = exo.duration
                        if (dur <= 0 || pendingResumeMs < dur - 15_000L) {
                            exo.seekTo(pendingResumeMs)
                        }
                        pendingResumeMs = 0L
                    }
                } else if (state == Player.STATE_BUFFERING) {
                    tvStatus.text = "缓冲中..."
                    loadingBox.visibility = View.VISIBLE
                } else if (state == Player.STATE_ENDED) {
                    saveProgress(true)
                    if (currentIdx < AnimePlaySession.episodes.lastIndex) {
                        switchEpisode(currentIdx + 1)
                    }
                }
                refreshPlayBtn()
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) {
                refreshPlayBtn()
                if (!isPlaying) saveProgress(false)
            }

            override fun onPlayerError(error: PlaybackException) {
                val r = resolvedStream
                // Automatic direct -> server proxy fallback on CORS/403/network error
                if (r != null && !usingProxy && r.mode != "local_cache" && r.proxyUrl.isNotBlank()) {
                    usingProxy = true
                    tvModeBadge.text = "服务端代理"
                    tvStatus.text = "直连受限，自动切至服务端代理..."
                    loadingBox.visibility = View.VISIBLE
                    playResolvedUrl(CinemaApi.fullUrl(this@AnimePlayerActivity, r.proxyUrl), r.isHls)
                    return
                }
                loadingBox.visibility = View.GONE
                Toast.makeText(
                    this@AnimePlayerActivity,
                    "播放失败(${error.errorCodeName})，请点击右上角「换源/线路」",
                    Toast.LENGTH_LONG
                ).show()
                setHudVisible(true)
            }
        })

        player = exo
        playerView.player = exo
        main.post(tickRunnable)
    }

    private fun bindControls() {
        findViewById<View>(R.id.ap_root).setOnClickListener { setHudVisible(!hudVisible) }
        playerView.setOnClickListener { setHudVisible(!hudVisible) }
        findViewById<View>(R.id.ap_btn_back).setOnClickListener { finish() }
        btnPlay.setOnClickListener { togglePlay() }
        btnPrev.setOnClickListener { if (currentIdx > 0) switchEpisode(currentIdx - 1) }
        btnNext.setOnClickListener { if (currentIdx < AnimePlaySession.episodes.lastIndex) switchEpisode(currentIdx + 1) }
        btnSpeed.setOnClickListener { showSpeedDialog() }
        findViewById<View>(R.id.ap_btn_eps).setOnClickListener { showEpisodesDialog() }
        findViewById<View>(R.id.ap_btn_source).setOnClickListener { showSourceDialog() }
        btnCache.setOnClickListener {
            if (serverCacheStatus == "done" && serverCacheTaskId > 0) {
                switchToLocalCache(serverCacheTaskId, serverCacheStreamUrl)
            } else {
                enqueueCurrentCache(silent = false)
            }
        }

        seekBar.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onStartTrackingTouch(sb: SeekBar?) {
                userSeeking = true
                scheduleHudHide(false)
            }

            override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                if (fromUser) {
                    val dur = player?.duration?.takeIf { it > 0 && it != C.TIME_UNSET } ?: 0L
                    if (dur > 0) tvPos.text = TimeFmt.formatMs(dur * progress / 1000L)
                }
            }

            override fun onStopTrackingTouch(sb: SeekBar?) {
                userSeeking = false
                val exo = player ?: return
                val dur = exo.duration.takeIf { it > 0 && it != C.TIME_UNSET } ?: return
                exo.seekTo(dur * (sb?.progress ?: 0) / 1000L)
                scheduleHudHide(true)
            }
        })
    }

    private fun matchEpisodeUrl(epSort: Double): String {
        val rd = activeSource()?.roads?.getOrNull(activeRoadIdx) ?: return ""
        val re = Regex("(?:第\\s*|ep\\s*|e\\s*)(\\d+(?:\\.\\d+)?)", RegexOption.IGNORE_CASE)
        val numRe = Regex("(\\d+(?:\\.\\d+)?)")
        for (ep in rd.episodes) {
            val m = re.find(ep.name) ?: numRe.find(ep.name)
            val v = m?.groupValues?.getOrNull(1)?.toDoubleOrNull()
            if (v != null && abs(v - epSort) < 0.01) return ep.url
        }
        val idx = epSort.roundToInt() - 1
        return rd.episodes.getOrNull(idx)?.url ?: rd.episodes.firstOrNull()?.url.orEmpty()
    }

    private fun stopCachePolling() {
        cachePollingActive = false
        main.removeCallbacks(cachePollRunnable)
    }

    private fun startCachePolling() {
        if (cachePollingActive) return
        cachePollingActive = true
        main.removeCallbacks(cachePollRunnable)
        main.postDelayed(cachePollRunnable, 2000L)
    }

    private fun renderCacheUi() {
        val isLocal = resolvedStream?.mode == "local_cache"
        val isDone = isLocal || serverCacheStatus == "done"
        val isBusy = serverCacheStatus in listOf("pending", "resolving", "downloading")
        val barVal = when {
            isDone -> 1000
            isBusy -> (serverCachePct.coerceIn(2.0, 100.0) * 10.0).toInt()
            else -> 0
        }
        cacheProgressBar.progress = barVal

        if (AnimePlaySession.subjectId <= 0 || isLocal) {
            btnCache.visibility = View.GONE
            return
        }
        btnCache.visibility = View.VISIBLE
        when {
            isDone -> {
                btnCache.text = "✓ 切本地播"
                btnCache.setTextColor(Color.parseColor("#86EFAC"))
            }
            isBusy -> {
                btnCache.text = "↓ 缓存 ${serverCachePct.toInt()}%"
                btnCache.setTextColor(Color.parseColor("#7DD3FC"))
            }
            else -> {
                btnCache.text = "↓ 缓存"
                btnCache.setTextColor(Color.parseColor("#F3F4F6"))
            }
        }
    }

    private fun switchToLocalCache(taskId: Int, streamUrl: String) {
        if (taskId <= 0 || resolvedStream?.mode == "local_cache" || isFinishing) return
        val exo = player ?: return
        val resumeMs = exo.currentPosition.coerceAtLeast(0L)
        val shouldPlay = exo.playWhenReady || exo.isPlaying
        val relUrl = streamUrl.ifBlank { "/api/anime/cache/stream/$taskId" }

        resolveSerial += 1
        stopCachePolling()
        manualForceOnline = false
        usingProxy = false
        pendingResumeMs = 0L
        serverCacheStatus = "done"
        serverCachePct = 100.0
        serverCacheTaskId = taskId
        serverCacheStreamUrl = relUrl
        resolvedStream = AnimeResolvedStream(
            mode = "local_cache",
            isHls = false,
            directUrl = relUrl,
            proxyUrl = relUrl,
            preferProxy = false,
            sourceKey = activeSourceKey
        )
        tvModeBadge.text = "本地缓存秒播"
        tvStatus.text = "已缓存完成，切换至本地秒播..."
        renderCacheUi()
        playResolvedUrl(
            CinemaApi.fullUrl(this, relUrl),
            isHls = false,
            startPositionMs = resumeMs,
            autoPlay = shouldPlay
        )
        Toast.makeText(this, "本集已缓存完成，已自动切换至本地秒播", Toast.LENGTH_SHORT).show()
    }

    private fun fetchEpisodeCacheStatus(expectedSerial: Int) {
        val sid = AnimePlaySession.subjectId
        val ep = currentEp() ?: return
        if (sid <= 0) return
        io.execute {
            runCatching {
                CinemaApi.getAnimeEpisodeCacheStatus(this, sid, ep.sort)
            }.onSuccess { st ->
                main.post {
                    if (expectedSerial != resolveSerial || isFinishing) return@post
                    val wasInProgress = serverCacheStatus in listOf("pending", "resolving", "downloading")
                    autoCacheOnWatch = st.autoCacheOnWatch
                    serverCacheStatus = if (st.cached) "done" else st.status
                    serverCachePct = if (st.cached) 100.0 else st.progressPct
                    serverCacheTaskId = st.taskId
                    serverCacheStreamUrl = st.streamUrl
                    renderCacheUi()
                    if (st.cached) {
                        stopCachePolling()
                        val isOnlinePlaying = resolvedStream != null && resolvedStream?.mode != "local_cache"
                        if (isOnlinePlaying && st.taskId > 0 && (wasInProgress || !manualForceOnline)) {
                            switchToLocalCache(st.taskId, st.streamUrl)
                        }
                    } else if (serverCacheStatus in listOf("pending", "resolving", "downloading")) {
                        startCachePolling()
                    } else {
                        stopCachePolling()
                    }
                }
            }
        }
    }

    private fun resolveAndPlay(forceOnline: Boolean = false, bypassCache: Boolean = false) {
        val ep = currentEp() ?: return
        val serial = ++resolveSerial
        stopCachePolling()
        resolvedStream = null
        usingProxy = false
        manualForceOnline = forceOnline
        pendingResumeMs = if (!ep.completed && ep.positionSec > 5) (ep.positionSec * 1000.0).toLong() else 0L
        serverCacheStatus = if (ep.cacheReady) "done" else "none"
        serverCachePct = if (ep.cacheReady) 100.0 else 0.0
        serverCacheTaskId = 0
        serverCacheStreamUrl = ""
        watchedPlayMs = 0L
        lastTickWallMs = 0L
        autoCacheTriggered = false
        seekBar.secondaryProgress = 0
        renderCacheUi()
        fetchEpisodeCacheStatus(serial)

        tvTitle.text = AnimePlaySession.subjectTitle
        val epName = ep.nameCn.ifBlank { ep.name }
        tvSub.text = "第 ${ep.epLabel} 集" + if (epName.isNotBlank()) " · $epName" else ""
        btnPrev.visibility = if (currentIdx > 0) View.VISIBLE else View.GONE
        btnNext.visibility = if (currentIdx < AnimePlaySession.episodes.lastIndex) View.VISIBLE else View.GONE

        tvStatus.text = if (ep.cacheReady && !forceOnline) "正在加载服务器本地缓存..." else "正在嗅探播放源（首次约 2~6 秒）..."
        tvModeBadge.text = "解析中"
        loadingBox.visibility = View.VISIBLE
        player?.stop()

        if (activeSourceKey.isBlank() && matchedSources().isNotEmpty()) {
            activeSourceKey = matchedSources().first().sourceKey
            activeRoadIdx = 0
        }
        val epUrl = matchEpisodeUrl(ep.sort)

        io.execute {
            try {
                val res = CinemaApi.resolveAnimeStream(
                    this,
                    subjectId = AnimePlaySession.subjectId.takeIf { it > 0 },
                    epSort = ep.sort,
                    sourceKey = activeSourceKey,
                    episodeUrl = epUrl,
                    forceOnline = forceOnline,
                    bypassCache = bypassCache
                )
                main.post {
                    if (serial != resolveSerial || isFinishing) return@post
                    resolvedStream = res
                    if (res.mode == "local_cache") {
                        usingProxy = false
                        tvModeBadge.text = "本地缓存秒播"
                        serverCacheStatus = "done"
                        serverCachePct = 100.0
                        stopCachePolling()
                        renderCacheUi()
                        playResolvedUrl(CinemaApi.fullUrl(this, res.directUrl), false)
                    } else if (!manualForceOnline && serverCacheStatus == "done" && serverCacheTaskId > 0) {
                        val relUrl = serverCacheStreamUrl.ifBlank { "/api/anime/cache/stream/$serverCacheTaskId" }
                        resolvedStream = AnimeResolvedStream("local_cache", false, relUrl, relUrl, false, activeSourceKey)
                        usingProxy = false
                        tvModeBadge.text = "本地缓存秒播"
                        stopCachePolling()
                        renderCacheUi()
                        playResolvedUrl(CinemaApi.fullUrl(this, relUrl), false)
                    } else {
                        val useProxy = res.preferProxy || res.directUrl.isBlank()
                        usingProxy = useProxy
                        tvModeBadge.text = if (useProxy) "服务端代理" else "上游直连"
                        val playUrl = if (useProxy) CinemaApi.fullUrl(this, res.proxyUrl) else res.directUrl
                        playResolvedUrl(playUrl, res.isHls)
                    }
                }
            } catch (e: Exception) {
                main.post {
                    if (serial != resolveSerial || isFinishing) return@post
                    loadingBox.visibility = View.GONE
                    tvModeBadge.text = "解析失败"
                    Toast.makeText(this, e.message ?: "解析失败，请切换源/线路", Toast.LENGTH_LONG).show()
                    setHudVisible(true)
                }
            }
        }
    }

    private fun playResolvedUrl(url: String, isHls: Boolean, startPositionMs: Long = 0L, autoPlay: Boolean = true) {
        val exo = player ?: return
        val builder = MediaItem.Builder().setUri(Uri.parse(url))
        if (isHls) {
            builder.setMimeType(MimeTypes.APPLICATION_M3U8)
        }
        if (startPositionMs > 0L) {
            exo.setMediaItem(builder.build(), startPositionMs)
        } else {
            exo.setMediaItem(builder.build())
        }
        exo.playbackParameters = PlaybackParameters(currentSpeed)
        exo.prepare()
        exo.playWhenReady = autoPlay
        scheduleHudHide(true)
    }

    private fun switchEpisode(nextIdx: Int) {
        saveProgress(true)
        currentIdx = nextIdx.coerceIn(0, AnimePlaySession.episodes.lastIndex)
        resolveAndPlay()
    }

    private fun enqueueCurrentCache(silent: Boolean = false) {
        val ep = currentEp() ?: return
        val sid = AnimePlaySession.subjectId
        if (sid <= 0) return
        if (serverCacheStatus == "done" || serverCacheStatus in listOf("pending", "resolving", "downloading")) return
        val serial = resolveSerial
        val epUrl = matchEpisodeUrl(ep.sort)
        val durSec = (player?.duration?.takeIf { it > 0 && it != C.TIME_UNSET } ?: 0L) / 1000.0
        io.execute {
            try {
                CinemaApi.enqueueAnimeCache(
                    this,
                    subjectId = sid,
                    subjectTitle = AnimePlaySession.subjectTitle,
                    sourceKey = activeSourceKey,
                    epSort = ep.sort,
                    epTitle = ep.nameCn.ifBlank { ep.name.ifBlank { "第${ep.epLabel}集" } },
                    episodeUrl = epUrl,
                    durationSec = durSec
                )
                main.post {
                    if (serial != resolveSerial || isFinishing) return@post
                    if (serverCacheStatus != "done") {
                        serverCacheStatus = "downloading"
                        if (serverCachePct < 2.0) serverCachePct = 2.0
                    }
                    renderCacheUi()
                    startCachePolling()
                    if (!silent) {
                        Toast.makeText(this, "第 ${ep.epLabel} 集已加入服务器缓存", Toast.LENGTH_SHORT).show()
                    }
                }
            } catch (e: Exception) {
                if (!silent) {
                    main.post { Toast.makeText(this, e.message, Toast.LENGTH_SHORT).show() }
                }
            }
        }
    }

    private fun showSourceDialog() {
        val sources = matchedSources()
        val entries = mutableListOf<Pair<String, () -> Unit>>()
        sources.forEach { src ->
            src.roads.forEachIndexed { rIdx, rd ->
                val active = src.sourceKey == activeSourceKey && rIdx == activeRoadIdx
                val label = "${src.sourceName} · ${rd.name} (${rd.episodes.size}集)" + if (active) "  ✓" else ""
                entries.add(label to {
                    activeSourceKey = src.sourceKey
                    activeRoadIdx = rIdx
                    resolveAndPlay(forceOnline = true)
                })
            }
        }
        val r = resolvedStream
        if (r != null && !usingProxy && r.proxyUrl.isNotBlank()) {
            entries.add("改走服务端代理流" to {
                usingProxy = true
                tvModeBadge.text = "服务端代理"
                playResolvedUrl(CinemaApi.fullUrl(this, r.proxyUrl), r.isHls)
            })
        }
        entries.add("↻ 重新嗅探当前线路" to { resolveAndPlay(forceOnline = true, bypassCache = true) })

        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("切换播放源 / 线路")
            .setItems(entries.map { it.first }.toTypedArray()) { _, which -> entries[which].second.invoke() }
            .setNegativeButton("取消", null)
            .show()
    }

    private var epDialogDesc: Boolean = false

    private fun showEpisodesDialog(rangeIndex: Int? = null) {
        val all = AnimePlaySession.episodes
        if (all.isEmpty()) return
        val ordered = all.mapIndexed { idx, ep -> idx to ep }.let { if (epDialogDesc) it.reversed() else it }
        val pageSize = when {
            ordered.size <= 60 -> ordered.size
            ordered.size <= 300 -> 50
            else -> 100
        }
        val totalPages = ((ordered.size + pageSize - 1) / pageSize).coerceAtLeast(1)
        val curPage = (rangeIndex ?: run {
            val pos = ordered.indexOfFirst { it.first == currentIdx }.coerceAtLeast(0)
            pos / pageSize
        }).coerceIn(0, totalPages - 1)

        val start = curPage * pageSize
        val end = (start + pageSize).coerceAtMost(ordered.size)
        val slice = ordered.subList(start, end)
        val rangeLabel = if (totalPages > 1) {
            "（${slice.first().second.epLabel}-${slice.last().second.epLabel} / 共${all.size}集）"
        } else {
            "（共${all.size}集）"
        }

        val labels = slice.map { (origIdx, ep) ->
            val mark = if (origIdx == currentIdx) "▶ " else ""
            val loc = if (ep.cacheReady) " [本地]" else ""
            val nm = ep.nameCn.ifBlank { ep.name }
            "${mark}第 ${ep.epLabel} 集$loc" + if (nm.isNotBlank()) " · $nm" else ""
        }.toTypedArray()

        val builder = AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("选择剧集$rangeLabel")
            .setItems(labels) { _, which -> switchEpisode(slice[which].first) }
            .setNegativeButton("关闭", null)
            .setPositiveButton(if (epDialogDesc) "切正序" else "切倒序") { _, _ ->
                epDialogDesc = !epDialogDesc
                showEpisodesDialog(0)
            }

        if (totalPages > 1) {
            builder.setNeutralButton("切换分段") { _, _ ->
                val rangeLabels = (0 until totalPages).map { p ->
                    val s = p * pageSize
                    val e = (s + pageSize).coerceAtMost(ordered.size)
                    val curMark = if (p == curPage) "  ✓" else ""
                    "第 ${ordered[s].second.epLabel} - ${ordered[e - 1].second.epLabel} 集$curMark"
                }.toTypedArray()
                AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                    .setTitle("选择集数分段")
                    .setItems(rangeLabels) { _, pickedPage -> showEpisodesDialog(pickedPage) }
                    .setNegativeButton("返回") { _, _ -> showEpisodesDialog(curPage) }
                    .show()
            }
        }
        builder.show()
    }

    private fun showSpeedDialog() {
        val speeds = floatArrayOf(0.75f, 1.0f, 1.25f, 1.5f, 2.0f)
        val labels = speeds.map { "${it}x" + if (abs(it - currentSpeed) < 0.01f) "  ✓" else "" }.toTypedArray()
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("播放倍速")
            .setItems(labels) { _, idx ->
                currentSpeed = speeds[idx]
                btnSpeed.text = "${currentSpeed}x"
                player?.playbackParameters = PlaybackParameters(currentSpeed)
            }
            .show()
    }

    private fun togglePlay() {
        val exo = player ?: return
        if (exo.isPlaying) exo.pause() else exo.play()
        scheduleHudHide(true)
    }

    private fun refreshPlayBtn() {
        btnPlay.text = if (player?.isPlaying == true) "❚❚ 暂停" else "▶ 播放"
    }

    private fun setHudVisible(visible: Boolean) {
        hudVisible = visible
        hud.visibility = if (visible) View.VISIBLE else View.GONE
        scheduleHudHide(visible)
    }

    private fun scheduleHudHide(enable: Boolean) {
        main.removeCallbacks(hideHudRunnable)
        if (enable && player?.isPlaying == true) {
            main.postDelayed(hideHudRunnable, 4000)
        }
    }

    private fun updateProgressUi() {
        val exo = player ?: return
        val pos = exo.currentPosition.coerceAtLeast(0L)
        val dur = exo.duration.takeIf { it > 0 && it != C.TIME_UNSET } ?: 0L
        val buf = exo.bufferedPosition.coerceAtLeast(0L)
        if (!userSeeking) {
            tvPos.text = TimeFmt.formatMs(pos)
            tvDur.text = TimeFmt.formatMs(dur)
            if (dur > 0) {
                seekBar.progress = ((pos * 1000L) / dur).toInt().coerceIn(0, 1000)
                seekBar.secondaryProgress = ((buf * 1000L) / dur).toInt().coerceIn(0, 1000)
            }
        }
        val now = System.currentTimeMillis()
        if (exo.isPlaying && resolvedStream != null && resolvedStream?.mode != "local_cache") {
            if (lastTickWallMs > 0L) {
                val dt = now - lastTickWallMs
                if (dt in 1..2500L) watchedPlayMs += dt
            }
            lastTickWallMs = now
            if (
                !autoCacheTriggered &&
                autoCacheOnWatch &&
                watchedPlayMs >= 15_000L &&
                serverCacheStatus == "none" &&
                AnimePlaySession.subjectId > 0
            ) {
                autoCacheTriggered = true
                enqueueCurrentCache(silent = true)
            }
        } else {
            lastTickWallMs = 0L
        }
        if (exo.isPlaying && pos > 5000L && now - lastSavedAt > 10_000L) {
            lastSavedAt = now
            saveProgress(false)
        }
    }

    private fun saveProgress(force: Boolean) {
        val sid = AnimePlaySession.subjectId
        val ep = currentEp() ?: return
        if (sid <= 0) return
        val exo = player ?: return
        val posSec = exo.currentPosition.coerceAtLeast(0L) / 1000.0
        val durSec = (exo.duration.takeIf { it > 0 && it != C.TIME_UNSET } ?: 0L) / 1000.0
        if (!force && posSec < 5.0) return
        if (posSec < 2.0) return
        val lineName = activeSource()?.roads?.getOrNull(activeRoadIdx)?.name.orEmpty()
        io.execute {
            runCatching {
                CinemaApi.saveAnimeProgress(
                    this,
                    subjectId = sid,
                    epSort = ep.sort,
                    epId = ep.epId,
                    epTitle = ep.nameCn.ifBlank { ep.name.ifBlank { "第${ep.epLabel}集" } },
                    subjectTitle = AnimePlaySession.subjectTitle,
                    coverUrl = AnimePlaySession.coverUrl,
                    positionSec = posSec,
                    durationSec = durSec,
                    sourceKey = activeSourceKey,
                    lineName = lineName
                )
            }
        }
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (event.action == KeyEvent.ACTION_DOWN) {
            when (event.keyCode) {
                KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE -> {
                    if (!hudVisible) {
                        togglePlay()
                        setHudVisible(true)
                        return true
                    }
                }
                KeyEvent.KEYCODE_DPAD_RIGHT -> {
                    if (!hudVisible) {
                        player?.let { it.seekTo((it.currentPosition + 15_000L).coerceAtMost(it.duration.coerceAtLeast(0L))) }
                        setHudVisible(true)
                        return true
                    }
                }
                KeyEvent.KEYCODE_DPAD_LEFT -> {
                    if (!hudVisible) {
                        player?.let { it.seekTo((it.currentPosition - 15_000L).coerceAtLeast(0L)) }
                        setHudVisible(true)
                        return true
                    }
                }
                KeyEvent.KEYCODE_MENU -> {
                    showSourceDialog()
                    return true
                }
            }
        }
        return super.dispatchKeyEvent(event)
    }

    override fun onPause() {
        super.onPause()
        saveProgress(true)
        player?.pause()
    }

    override fun onDestroy() {
        stopCachePolling()
        main.removeCallbacks(tickRunnable)
        main.removeCallbacks(hideHudRunnable)
        player?.release()
        player = null
        super.onDestroy()
    }
}
