package cn.gxd99999.cinema

import android.app.AlertDialog
import android.content.Context
import android.graphics.Color
import android.media.AudioManager
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.InputType
import android.view.GestureDetector
import android.view.HapticFeedbackConstants
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.widget.EditText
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
import androidx.media3.common.TrackSelectionOverride
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.ui.PlayerView
import cn.gxd99999.cinema.data.CinemaApi
import cn.gxd99999.cinema.data.MediaFileInfo
import cn.gxd99999.cinema.data.MediaItemDetail
import cn.gxd99999.cinema.data.Prefs
import cn.gxd99999.cinema.ui.TimeFmt
import java.net.URLEncoder
import java.util.Locale
import java.util.concurrent.Executors
import kotlin.math.abs

@OptIn(UnstableApi::class)
class PlayerActivity : AppCompatActivity() {

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    private var player: ExoPlayer? = null
    private lateinit var playerRoot: View
    private lateinit var playerView: PlayerView
    private lateinit var hudContainer: View
    private lateinit var pbLoading: ProgressBar
    private lateinit var tvBoostBadge: TextView
    private lateinit var tvGestureHint: TextView
    private lateinit var seekBar: SeekBar
    private lateinit var tvPos: TextView
    private lateinit var tvDur: TextView
    private lateinit var btnPlayPause: TextView
    private lateinit var btnSleep: TextView
    private lateinit var btnQuality: TextView
    private lateinit var btnSpeed: TextView
    private lateinit var btnEpisodes: TextView

    private var itemId: Int = 0
    private var currentFileId: Int = 0
    private var detail: MediaItemDetail? = null
    private var currentFile: MediaFileInfo? = null

    private var currentQuality: String = "original"
    private var baseOffsetMs: Long = 0L
    private var selectedServerAudioIndex: Int? = null
    private var selectedServerSubKey: String? = null // null = default auto, "" = off

    private var currentSpeed: Float = 1.0f
    private var sleepEndElapsedMs: Long = 0L
    private var userSeeking: Boolean = false
    private var hudVisible: Boolean = true
    private var lastSavedTs: Long = 0L

    private val hideHudRunnable = Runnable { setHudVisible(false) }
    private val hideHintRunnable = Runnable { tvGestureHint.visibility = View.GONE }
    private val tickRunnable = object : Runnable {
        override fun run() {
            updateProgressUi()
            main.postDelayed(this, 500)
        }
    }

    private fun isTranscodeMode(): Boolean = currentQuality != "original"

    private fun totalDurationMs(): Long {
        val fileDur = ((currentFile?.duration ?: 0.0) * 1000.0).toLong()
        if (isTranscodeMode()) return fileDur
        val exoDur = player?.duration?.takeIf { it > 0 && it != C.TIME_UNSET } ?: 0L
        return if (exoDur > 0) exoDur else fileDur
    }

    private fun currentAbsPosMs(): Long {
        val raw = player?.currentPosition?.coerceAtLeast(0L) ?: 0L
        return if (isTranscodeMode()) baseOffsetMs + raw else raw
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_player)
        enterImmersive()

        itemId = intent.getIntExtra("item_id", 0)
        currentFileId = intent.getIntExtra("file_id", 0)
        if (itemId <= 0) {
            finish()
            return
        }

        currentQuality = Prefs.getDefaultPlaybackQuality(this)

        playerRoot = findViewById(R.id.player_root)
        playerView = findViewById(R.id.player_view)
        hudContainer = findViewById(R.id.hud_container)
        pbLoading = findViewById(R.id.pb_loading)
        tvBoostBadge = findViewById(R.id.tv_boost_badge)
        tvGestureHint = findViewById(R.id.tv_gesture_hint)
        seekBar = findViewById(R.id.seek_bar)
        tvPos = findViewById(R.id.tv_pos)
        tvDur = findViewById(R.id.tv_dur)
        btnPlayPause = findViewById(R.id.btn_play_pause)
        btnSleep = findViewById(R.id.btn_sleep)
        btnQuality = findViewById(R.id.btn_quality)
        btnSpeed = findViewById(R.id.btn_speed)
        btnEpisodes = findViewById(R.id.btn_episodes)

        bindControls()
        initExoPlayer()
        setupTouchGestures()
        loadItemAndPlay()
    }

    private fun enterImmersive() {
        WindowCompat.setDecorFitsSystemWindows(window, false)
        val controller = WindowInsetsControllerCompat(window, window.decorView)
        controller.hide(WindowInsetsCompat.Type.systemBars())
        controller.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
    }

    private fun initExoPlayer() {
        val headers = mutableMapOf<String, String>()
        val authToken = Prefs.getAuthToken(this)
        if (authToken.isNotBlank()) {
            headers["Authorization"] = "Bearer $authToken"
        }
        if (Prefs.privateToken.isNotBlank()) {
            headers["X-Private-Token"] = Prefs.privateToken
        }
        val dataSourceFactory = DefaultHttpDataSource.Factory()
            .setConnectTimeoutMs(12_000)
            .setReadTimeoutMs(30_000)
            .setAllowCrossProtocolRedirects(true)
            .setDefaultRequestProperties(headers)

        val renderersFactory = DefaultRenderersFactory(this)
            .setExtensionRendererMode(DefaultRenderersFactory.EXTENSION_RENDERER_MODE_ON)

        val exo = ExoPlayer.Builder(this, renderersFactory)
            .setMediaSourceFactory(DefaultMediaSourceFactory(dataSourceFactory))
            .build()

        exo.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(state: Int) {
                pbLoading.visibility = if (state == Player.STATE_BUFFERING) View.VISIBLE else View.GONE
                if (state == Player.STATE_ENDED) {
                    val dur = totalDurationMs()
                    val pos = currentAbsPosMs()
                    // Avoid prematurely advancing if a transcoded stream dropped early
                    if (dur <= 0 || pos >= dur - 15_000L) {
                        saveCurrentProgress(forceComplete = true)
                        playNextEpisodeIfAvailable()
                    }
                }
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) {
                btnPlayPause.text = if (isPlaying) "❚❚ 暂停" else "▶ 播放"
                playerRoot.keepScreenOn = isPlaying
                if (isPlaying) scheduleHideHud() else {
                    main.removeCallbacks(hideHudRunnable)
                    saveCurrentProgress()
                }
            }

            override fun onPlayerError(error: PlaybackException) {
                pbLoading.visibility = View.GONE
                Toast.makeText(
                    this@PlayerActivity,
                    "播放出错：${error.errorCodeName}，可尝试切换更低画质或重试",
                    Toast.LENGTH_LONG
                ).show()
            }
        })

        player = exo
        playerView.player = exo
    }

    private fun bindControls() {
        findViewById<View>(R.id.btn_player_back).setOnClickListener {
            saveCurrentProgress()
            finish()
        }
        btnPlayPause.setOnClickListener { togglePlayPause() }
        findViewById<View>(R.id.btn_rew).setOnClickListener { seekByMs(-10_000) }
        findViewById<View>(R.id.btn_fwd).setOnClickListener { seekByMs(10_000) }
        btnSleep.setOnClickListener { showSleepTimerDialog() }
        btnQuality.setOnClickListener { showQualityDialog() }
        findViewById<View>(R.id.btn_audio).setOnClickListener { showAudioDialog() }
        findViewById<View>(R.id.btn_subtitle).setOnClickListener { showSubtitleDialog() }
        btnSpeed.setOnClickListener { showSpeedDialog() }
        btnEpisodes.setOnClickListener { showEpisodesDialog() }

        seekBar.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                if (fromUser) {
                    val dur = totalDurationMs()
                    tvPos.text = TimeFmt.formatMs(dur * progress / 1000L)
                }
            }

            override fun onStartTrackingTouch(sb: SeekBar?) {
                userSeeking = true
                main.removeCallbacks(hideHudRunnable)
            }

            override fun onStopTrackingTouch(sb: SeekBar?) {
                userSeeking = false
                val dur = totalDurationMs()
                val target = dur * (sb?.progress ?: 0) / 1000L
                seekToAbsMs(target)
                scheduleHideHud()
            }
        })
    }

    private fun loadItemAndPlay() {
        pbLoading.visibility = View.VISIBLE
        io.execute {
            try {
                val d = CinemaApi.getItemDetail(this, itemId)
                val targetId = if (currentFileId > 0) currentFileId else d.resumeFileId
                val file = d.files.find { it.id == targetId } ?: d.files.firstOrNull()
                main.post {
                    detail = d
                    if (file == null) {
                        Toast.makeText(this, "未找到可播放文件", Toast.LENGTH_SHORT).show()
                        finish()
                    } else {
                        btnEpisodes.visibility = if (d.files.size > 1) View.VISIBLE else View.GONE
                        val explicitStartMs = intent.getLongExtra("start_pos_ms", -1L)
                        val resumeMs = when {
                            explicitStartMs >= 0L -> explicitStartMs
                            file.positionSec > 5.0 && !file.completed -> (file.positionSec * 1000.0).toLong()
                            else -> 0L
                        }
                        selectedServerAudioIndex = null
                        selectedServerSubKey = null
                        startMediaFile(d, file, resumeMs, announceResume = resumeMs > 0 && explicitStartMs < 0L)
                    }
                }
            } catch (e: Exception) {
                main.post {
                    Toast.makeText(this, "获取视频信息失败：${e.message}", Toast.LENGTH_LONG).show()
                    finish()
                }
            }
        }
    }

    private fun startMediaFile(
        d: MediaItemDetail,
        file: MediaFileInfo,
        startPosMs: Long,
        announceResume: Boolean = false
    ) {
        currentFile = file
        currentFileId = file.id

        val titleText = if (d.files.size > 1) "${d.summary.title} · ${file.episodeTitle}" else d.summary.title
        findViewById<TextView>(R.id.tv_player_title).text = titleText

        val qLabel = Prefs.qualityLabel(currentQuality)
        btnQuality.text = qLabel

        val badge = findViewById<TextView>(R.id.tv_player_badge)
        if (isTranscodeMode()) {
            badge.text = "GPU 转码 · $qLabel"
            badge.setTextColor(Color.parseColor("#E5A93C"))
        } else {
            val res = TimeFmt.resolution(file.width, file.height)
            val parts = listOfNotNull(
                "硬解原画",
                res.takeIf { it.isNotEmpty() },
                file.videoCodec.uppercase().takeIf { it.isNotEmpty() }
            )
            badge.text = parts.joinToString(" · ")
            badge.setTextColor(Color.parseColor("#7EE787"))
        }

        val exo = player ?: return
        pbLoading.visibility = View.VISIBLE

        if (!isTranscodeMode()) {
            // Direct Play (LAN / Original)
            baseOffsetMs = 0L
            val streamUrl = CinemaApi.fullUrl(this, file.streamUrl)
            val subConfigs = file.subtitles
                .filter { it.source == "external" && it.vttUrl.isNotBlank() }
                .mapIndexed { idx, sub ->
                    MediaItem.SubtitleConfiguration.Builder(Uri.parse(CinemaApi.fullUrl(this, sub.vttUrl)))
                        .setMimeType(MimeTypes.TEXT_VTT)
                        .setLanguage(sub.language.ifBlank { "zh" })
                        .setLabel(sub.label)
                        .setSelectionFlags(if (idx == 0) C.SELECTION_FLAG_DEFAULT else 0)
                        .build()
                }

            val mediaItem = MediaItem.Builder()
                .setUri(Uri.parse(streamUrl))
                .setSubtitleConfigurations(subConfigs)
                .build()

            exo.setMediaItem(mediaItem)
            exo.playbackParameters = PlaybackParameters(currentSpeed)
            exo.prepare()
            if (startPosMs > 0L) {
                exo.seekTo(startPosMs)
            }
            exo.playWhenReady = true
        } else {
            // Downscaled Server Transcode (WAN 720p / 480p / 360p)
            val safeStartMs = startPosMs.coerceIn(0L, totalDurationMs().coerceAtLeast(1L))
            baseOffsetMs = safeStartMs
            val startSec = safeStartMs / 1000.0

            val chosenSub = resolveTranscodeSubtitle(file)
            val burnSubIdx = if (chosenSub != null && !chosenSub.isText && chosenSub.key.startsWith("int_")) {
                chosenSub.key.removePrefix("int_").toIntOrNull()
            } else null

            val params = mutableListOf<String>()
            params.add("quality=$currentQuality")
            if (startSec > 0.5) params.add(String.format(Locale.US, "start=%.2f", startSec))
            selectedServerAudioIndex?.let { params.add("audio=$it") }
            burnSubIdx?.let { params.add("burn_sub=$it") }
            val authTk = Prefs.getAuthToken(this)
            if (authTk.isNotBlank()) {
                params.add("at=${URLEncoder.encode(authTk, "UTF-8")}")
            }
            if (Prefs.privateToken.isNotBlank()) {
                params.add("pt=${URLEncoder.encode(Prefs.privateToken, "UTF-8")}")
            }
            val url = "${Prefs.getServerUrl(this)}/api/webstream/${file.id}?${params.joinToString("&")}"

            val subConfigs = mutableListOf<MediaItem.SubtitleConfiguration>()
            if (chosenSub != null && chosenSub.isText && chosenSub.vttUrl.isNotBlank()) {
                val baseVtt = "${Prefs.getServerUrl(this)}/api/subtitle/${file.id}/${chosenSub.key}.vtt"
                val subParams = mutableListOf<String>()
                if (startSec > 0.5) subParams.add(String.format(Locale.US, "offset=%.2f", startSec))
                if (authTk.isNotBlank()) {
                    subParams.add("at=${URLEncoder.encode(authTk, "UTF-8")}")
                }
                if (Prefs.privateToken.isNotBlank()) {
                    subParams.add("pt=${URLEncoder.encode(Prefs.privateToken, "UTF-8")}")
                }
                val vttFull = if (subParams.isEmpty()) baseVtt else "$baseVtt?${subParams.joinToString("&")}"
                subConfigs.add(
                    MediaItem.SubtitleConfiguration.Builder(Uri.parse(vttFull))
                        .setMimeType(MimeTypes.TEXT_VTT)
                        .setLanguage(chosenSub.language.ifBlank { "zh" })
                        .setLabel(chosenSub.label)
                        .setSelectionFlags(C.SELECTION_FLAG_DEFAULT)
                        .build()
                )
            }

            val mediaItem = MediaItem.Builder()
                .setUri(Uri.parse(url))
                .setSubtitleConfigurations(subConfigs)
                .build()

            exo.setMediaItem(mediaItem)
            exo.playbackParameters = PlaybackParameters(currentSpeed)
            exo.prepare()
            exo.playWhenReady = true
        }

        if (announceResume) {
            val modeTxt = if (isTranscodeMode()) "$qLabel 续播至 " else "已续播至 "
            showHint("$modeTxt${TimeFmt.formatMs(startPosMs)}")
        }
        setHudVisible(true)
        scheduleHideHud()
    }

    private fun resolveTranscodeSubtitle(file: MediaFileInfo) = when (selectedServerSubKey) {
        "" -> null // explicitly off
        null -> {
            // Auto pick external Chinese > internal Chinese text > any text
            file.subtitles.firstOrNull { it.source == "external" && it.language == "zh" }
                ?: file.subtitles.firstOrNull { it.source == "internal" && it.isText && it.language == "zh" }
                ?: file.subtitles.firstOrNull { it.isText }
        }
        else -> file.subtitles.firstOrNull { it.key == selectedServerSubKey }
    }

    private fun reloadAt(targetMs: Long) {
        val d = detail ?: return
        val f = currentFile ?: return
        startMediaFile(d, f, targetMs, announceResume = false)
    }

    private fun seekToAbsMs(targetMs: Long) {
        val dur = totalDurationMs()
        val clamped = if (dur > 0) targetMs.coerceIn(0L, dur) else targetMs.coerceAtLeast(0L)
        if (!isTranscodeMode()) {
            player?.seekTo(clamped)
        } else {
            reloadAt(clamped)
        }
    }

    private fun playNextEpisodeIfAvailable() {
        val d = detail ?: return
        val idx = d.files.indexOfFirst { it.id == currentFileId }
        if (idx >= 0 && idx + 1 < d.files.size) {
            val next = d.files[idx + 1]
            selectedServerAudioIndex = null
            selectedServerSubKey = null
            showHint("即将连播：${next.episodeTitle}")
            startMediaFile(d, next, 0L)
        }
    }

    private fun togglePlayPause() {
        val exo = player ?: return
        if (exo.isPlaying) {
            exo.pause()
            showHint("已暂停")
        } else {
            exo.play()
            showHint("继续播放")
        }
        setHudVisible(true)
    }

    private fun seekByMs(deltaMs: Long) {
        val dur = totalDurationMs().takeIf { it > 0 } ?: Long.MAX_VALUE
        val target = (currentAbsPosMs() + deltaMs).coerceIn(0L, dur)
        seekToAbsMs(target)
        val sign = if (deltaMs >= 0) "+" else ""
        showHint("${sign}${deltaMs / 1000}s · ${TimeFmt.formatMs(target)}")
    }

    private fun updateProgressUi() {
        val exo = player ?: return
        val dur = totalDurationMs()
        val pos = currentAbsPosMs()
        if (!userSeeking && dur > 0) {
            tvPos.text = TimeFmt.formatMs(pos)
            tvDur.text = TimeFmt.formatMs(dur)
            seekBar.progress = ((pos * 1000L) / dur).toInt().coerceIn(0, 1000)
        }
        val now = System.currentTimeMillis()
        if (exo.isPlaying && pos > 3000L && now - lastSavedTs > 5000L) {
            saveCurrentProgress()
        }
        checkSleepTimerTick()
    }

    private fun checkSleepTimerTick() {
        if (sleepEndElapsedMs <= 0L) return
        val remainMs = sleepEndElapsedMs - SystemClock.elapsedRealtime()
        if (remainMs <= 0L) {
            sleepEndElapsedMs = 0L
            updateSleepButtonUi(0L)
            saveCurrentProgress()
            player?.pause()
            playerRoot.keepScreenOn = false
            Toast.makeText(this, "定时已到，已停止播放", Toast.LENGTH_LONG).show()
            finish()
        } else {
            updateSleepButtonUi(remainMs)
        }
    }

    private fun updateSleepButtonUi(remainMs: Long) {
        if (remainMs <= 0L) {
            btnSleep.text = "定时"
            btnSleep.setTextColor(Color.WHITE)
        } else {
            val sec = (remainMs + 999L) / 1000L
            btnSleep.text = "⏱ ${TimeFmt.formatSec(sec.toDouble())}"
            btnSleep.setTextColor(Color.parseColor("#E5A93C"))
        }
    }

    private fun setSleepTimerMinutes(minutes: Int) {
        if (minutes <= 0) {
            sleepEndElapsedMs = 0L
            updateSleepButtonUi(0L)
            showHint("已关闭定时停止")
        } else {
            val durMs = minutes * 60_000L
            sleepEndElapsedMs = SystemClock.elapsedRealtime() + durMs
            updateSleepButtonUi(durMs)
            showHint("已设定 $minutes 分钟后停止播放")
        }
    }

    private fun showSleepTimerDialog() {
        val active = sleepEndElapsedMs > 0L
        val items = mutableListOf(
            "15 分钟",
            "30 分钟",
            "1 小时（60 分钟）",
            "自定义分钟数..."
        )
        if (active) {
            items.add(0, "关闭当前定时")
        }
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("定时关闭")
            .setItems(items.toTypedArray()) { _, which ->
                val idx = if (active) which - 1 else which
                when (idx) {
                    -1 -> setSleepTimerMinutes(0)
                    0 -> setSleepTimerMinutes(15)
                    1 -> setSleepTimerMinutes(30)
                    2 -> setSleepTimerMinutes(60)
                    3 -> showCustomSleepDialog()
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun showCustomSleepDialog() {
        val input = EditText(this).apply {
            hint = "请输入分钟数（例如 45）"
            inputType = InputType.TYPE_CLASS_NUMBER
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            setPadding(40, 28, 40, 28)
        }
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("自定义定时关闭（分钟）")
            .setView(input)
            .setNegativeButton("取消", null)
            .setPositiveButton("确定") { _, _ ->
                val mins = input.text.toString().trim().toIntOrNull()
                if (mins == null || mins <= 0 || mins > 600) {
                    Toast.makeText(this, "请输入 1~600 之间的分钟数", Toast.LENGTH_SHORT).show()
                } else {
                    setSleepTimerMinutes(mins)
                }
            }
            .show()
    }

    private fun saveCurrentProgress(forceComplete: Boolean = false) {
        val fId = currentFileId
        if (fId <= 0) return
        val durSec = totalDurationMs() / 1000.0
        val posSec = if (forceComplete && durSec > 0) durSec else currentAbsPosMs() / 1000.0
        if (posSec < 1.0) return
        lastSavedTs = System.currentTimeMillis()
        io.execute {
            runCatching { CinemaApi.saveProgress(this, fId, posSec, durSec) }
        }
    }

    private fun showQualityDialog() {
        val keys = arrayOf("original", "720p", "480p", "360p")
        val labels = arrayOf(
            "原画直连（内网推荐，零转码）" + if (currentQuality == "original") "  ✓" else "",
            "720P 省流（约 1.2~1.8 Mbps）" + if (currentQuality == "720p") "  ✓" else "",
            "480P 极速（约 0.5~0.9 Mbps，弱网稳播）" + if (currentQuality == "480p") "  ✓" else "",
            "360P 流畅（约 0.3~0.5 Mbps，极省流）" + if (currentQuality == "360p") "  ✓" else ""
        )
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("切换画质")
            .setItems(labels) { _, which ->
                val chosen = keys[which]
                if (chosen != currentQuality) {
                    val pos = currentAbsPosMs()
                    currentQuality = chosen
                    showHint("切换至 ${Prefs.qualityLabel(chosen)}...")
                    reloadAt(pos)
                }
            }
            .show()
    }

    private fun showAudioDialog() {
        if (isTranscodeMode()) {
            val tracks = currentFile?.audioTracks ?: emptyList()
            if (tracks.isEmpty()) {
                Toast.makeText(this, "当前视频无可选音轨", Toast.LENGTH_SHORT).show()
                return
            }
            val labels = tracks.mapIndexed { idx, a ->
                val active = (selectedServerAudioIndex == null && idx == 0) || selectedServerAudioIndex == a.index
                a.label + if (active) "  ✓" else ""
            }.toTypedArray()
            AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                .setTitle("选择音轨")
                .setItems(labels) { _, which ->
                    val pos = currentAbsPosMs()
                    selectedServerAudioIndex = tracks[which].index
                    showHint("切换音轨：${tracks[which].label}")
                    reloadAt(pos)
                }
                .show()
            return
        }
        showExoTrackDialog(C.TRACK_TYPE_AUDIO, "选择音轨")
    }

    private fun showSubtitleDialog() {
        if (isTranscodeMode()) {
            val file = currentFile ?: return
            val subs = file.subtitles
            val curSub = resolveTranscodeSubtitle(file)
            val labels = mutableListOf("关闭字幕" + if (curSub == null) "  ✓" else "")
            subs.forEach { s ->
                val mark = if (curSub?.key == s.key) "  ✓" else ""
                val extra = if (!s.isText) " · 烧录" else ""
                labels.add("${s.label}$extra$mark")
            }
            AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                .setTitle("选择字幕")
                .setItems(labels.toTypedArray()) { _, which ->
                    val pos = currentAbsPosMs()
                    if (which == 0) {
                        selectedServerSubKey = ""
                        showHint("字幕已关闭")
                    } else {
                        val picked = subs[which - 1]
                        selectedServerSubKey = picked.key
                        showHint("字幕：${picked.label}")
                    }
                    reloadAt(pos)
                }
                .show()
            return
        }
        showExoTrackDialog(C.TRACK_TYPE_TEXT, "选择字幕")
    }

    private fun showExoTrackDialog(trackType: Int, title: String) {
        val exo = player ?: return
        val groups = exo.currentTracks.groups.filter { it.type == trackType }
        val labels = mutableListOf<String>()
        val actions = mutableListOf<() -> Unit>()

        if (trackType == C.TRACK_TYPE_TEXT) {
            labels.add("关闭字幕")
            actions.add {
                exo.trackSelectionParameters = exo.trackSelectionParameters.buildUpon()
                    .setTrackTypeDisabled(C.TRACK_TYPE_TEXT, true)
                    .build()
                showHint("字幕已关闭")
            }
        }

        var count = 0
        for (g in groups) {
            for (i in 0 until g.length) {
                if (!g.isTrackSupported(i)) continue
                count++
                val fmt = g.getTrackFormat(i)
                val selectedMark = if (g.isTrackSelected(i)) "  ✓" else ""
                val lang = when (fmt.language?.lowercase()) {
                    "chi", "zho", "zh", "zh-cn" -> "中文"
                    "eng", "en" -> "英语"
                    "jpn", "ja" -> "日语"
                    else -> fmt.language ?: ""
                }
                val name = fmt.label?.takeIf { it.isNotBlank() }
                    ?: lang.takeIf { it.isNotBlank() }
                    ?: (if (trackType == C.TRACK_TYPE_AUDIO) "音轨 $count" else "字幕 $count")
                val extra = if (trackType == C.TRACK_TYPE_AUDIO && fmt.channelCount > 0) {
                    " (${fmt.channelCount}ch)"
                } else ""
                labels.add("$name$extra$selectedMark")
                actions.add {
                    exo.trackSelectionParameters = exo.trackSelectionParameters.buildUpon()
                        .setTrackTypeDisabled(trackType, false)
                        .setOverrideForType(TrackSelectionOverride(g.mediaTrackGroup, listOf(i)))
                        .build()
                    showHint("已切换：$name")
                }
            }
        }

        if (labels.isEmpty()) {
            Toast.makeText(this, "当前视频无可选轨道", Toast.LENGTH_SHORT).show()
            return
        }

        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle(title)
            .setItems(labels.toTypedArray()) { _, which -> actions[which]() }
            .show()
    }

    private fun showSpeedDialog() {
        val speeds = floatArrayOf(0.75f, 1.0f, 1.25f, 1.5f, 2.0f)
        val labels = speeds.map { s -> "${s}x" + if (s == currentSpeed) "  ✓" else "" }.toTypedArray()
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("播放倍速")
            .setItems(labels) { _, which ->
                currentSpeed = speeds[which]
                player?.playbackParameters = PlaybackParameters(currentSpeed)
                btnSpeed.text = "${currentSpeed}x"
                showHint("倍速：${currentSpeed}x")
            }
            .show()
    }

    private fun showEpisodesDialog() {
        val d = detail ?: return
        val labels = d.files.map { f ->
            val cur = if (f.id == currentFileId) "  ▶ 当前" else ""
            "${f.episodeTitle} (${TimeFmt.formatSec(f.duration)})$cur"
        }.toTypedArray()
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("选择剧集 / 分段")
            .setItems(labels) { _, which ->
                saveCurrentProgress()
                selectedServerAudioIndex = null
                selectedServerSubKey = null
                startMediaFile(d, d.files[which], 0L)
            }
            .show()
    }

    private fun setupTouchGestures() {
        val audioManager = getSystemService(Context.AUDIO_SERVICE) as AudioManager
        val maxVol = audioManager.getStreamMaxVolume(AudioManager.STREAM_MUSIC).coerceAtLeast(1)

        var mode = 0 // 0=none, 1=seek, 2=brightness, 3=volume
        var longPressBoosting = false
        var startX = 0f
        var startY = 0f
        var startPosMs = 0L
        var startVol = 0
        var startBright = 0.5f

        val detector = GestureDetector(this, object : GestureDetector.SimpleOnGestureListener() {
            override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
                setHudVisible(!hudVisible)
                if (hudVisible) scheduleHideHud()
                return true
            }

            override fun onDoubleTap(e: MotionEvent): Boolean {
                val w = playerView.width.coerceAtLeast(1)
                when {
                    e.x < w * 0.40f -> seekByMs(-10_000)
                    e.x > w * 0.60f -> seekByMs(10_000)
                    else -> togglePlayPause()
                }
                return true
            }

            override fun onLongPress(e: MotionEvent) {
                val w = playerView.width.coerceAtLeast(1)
                val exo = player ?: return
                if (mode == 0 && e.x >= w * 0.50f) {
                    longPressBoosting = true
                    if (!exo.isPlaying) exo.play()
                    exo.playbackParameters = PlaybackParameters(3.0f)
                    tvBoostBadge.visibility = View.VISIBLE
                    playerView.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
                }
            }
        })

        playerView.setOnTouchListener { _, ev ->
            detector.onTouchEvent(ev)
            when (ev.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    mode = 0
                    longPressBoosting = false
                    startX = ev.x
                    startY = ev.y
                    startPosMs = currentAbsPosMs()
                    startVol = audioManager.getStreamVolume(AudioManager.STREAM_MUSIC)
                    startBright = window.attributes.screenBrightness.let { if (it < 0) 0.5f else it }
                }
                MotionEvent.ACTION_MOVE -> {
                    if (longPressBoosting) return@setOnTouchListener true
                    val dx = ev.x - startX
                    val dy = startY - ev.y
                    val w = playerView.width.coerceAtLeast(1)
                    val h = playerView.height.coerceAtLeast(1)
                    if (mode == 0 && (abs(dx) > 30 || abs(dy) > 30)) {
                        mode = if (abs(dx) > abs(dy)) 1 else if (startX < w / 2f) 2 else 3
                    }
                    when (mode) {
                        1 -> {
                            val dur = totalDurationMs()
                            val target = (startPosMs + (dx / w * 180_000f).toLong()).coerceIn(0L, dur.coerceAtLeast(1L))
                            showHint("${TimeFmt.formatMs(target)} / ${TimeFmt.formatMs(dur)}")
                        }
                        2 -> {
                            val b = (startBright + dy / h).coerceIn(0.05f, 1.0f)
                            window.attributes = window.attributes.apply { screenBrightness = b }
                            showHint("亮度 ${(b * 100).toInt()}%")
                        }
                        3 -> {
                            val v = (startVol + (dy / h * maxVol)).toInt().coerceIn(0, maxVol)
                            audioManager.setStreamVolume(AudioManager.STREAM_MUSIC, v, 0)
                            showHint("音量 ${(v * 100) / maxVol}%")
                        }
                    }
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    if (longPressBoosting) {
                        longPressBoosting = false
                        player?.playbackParameters = PlaybackParameters(currentSpeed)
                        tvBoostBadge.visibility = View.GONE
                    } else if (mode == 1) {
                        val dx = ev.x - startX
                        val w = playerView.width.coerceAtLeast(1)
                        val dur = totalDurationMs()
                        val target = (startPosMs + (dx / w * 180_000f).toLong()).coerceIn(0L, dur.coerceAtLeast(1L))
                        seekToAbsMs(target)
                    }
                    mode = 0
                }
            }
            true
        }
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (event.action == KeyEvent.ACTION_DOWN) {
            when (event.keyCode) {
                KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE -> {
                    if (!hudVisible) {
                        togglePlayPause()
                        btnPlayPause.requestFocus()
                        return true
                    }
                }
                KeyEvent.KEYCODE_DPAD_LEFT -> {
                    if (!hudVisible) {
                        seekByMs(-15_000)
                        return true
                    }
                }
                KeyEvent.KEYCODE_DPAD_RIGHT -> {
                    if (!hudVisible) {
                        seekByMs(15_000)
                        return true
                    }
                }
                KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_DPAD_DOWN, KeyEvent.KEYCODE_MENU -> {
                    if (!hudVisible) {
                        setHudVisible(true)
                        btnPlayPause.requestFocus()
                        scheduleHideHud()
                        return true
                    } else {
                        scheduleHideHud()
                    }
                }
                KeyEvent.KEYCODE_BACK -> {
                    if (hudVisible) {
                        setHudVisible(false)
                        return true
                    }
                    saveCurrentProgress()
                    finish()
                    return true
                }
            }
        }
        return super.dispatchKeyEvent(event)
    }

    private fun setHudVisible(visible: Boolean) {
        hudVisible = visible
        hudContainer.visibility = if (visible) View.VISIBLE else View.GONE
    }

    private fun scheduleHideHud() {
        main.removeCallbacks(hideHudRunnable)
        main.postDelayed(hideHudRunnable, 4000)
    }

    private fun showHint(msg: String) {
        tvGestureHint.text = msg
        tvGestureHint.visibility = View.VISIBLE
        main.removeCallbacks(hideHintRunnable)
        main.postDelayed(hideHintRunnable, 1500)
    }

    override fun onStart() {
        super.onStart()
        main.post(tickRunnable)
    }

    override fun onPause() {
        super.onPause()
        saveCurrentProgress()
        player?.pause()
    }

    override fun onStop() {
        super.onStop()
        main.removeCallbacks(tickRunnable)
        main.removeCallbacks(hideHudRunnable)
        main.removeCallbacks(hideHintRunnable)
    }

    override fun onDestroy() {
        saveCurrentProgress()
        player?.release()
        player = null
        super.onDestroy()
    }
}
