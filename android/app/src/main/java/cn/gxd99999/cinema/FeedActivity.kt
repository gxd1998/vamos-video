package cn.gxd99999.cinema

import android.app.AlertDialog
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.view.GestureDetector
import android.view.HapticFeedbackConstants
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.ProgressBar
import android.widget.SeekBar
import android.widget.TextView
import android.widget.Toast
import androidx.annotation.OptIn
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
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
import androidx.recyclerview.widget.RecyclerView
import androidx.viewpager2.widget.ViewPager2
import cn.gxd99999.cinema.data.CinemaApi
import cn.gxd99999.cinema.data.FeedEntry
import cn.gxd99999.cinema.data.ImageLoader
import cn.gxd99999.cinema.data.LibraryInfo
import cn.gxd99999.cinema.data.Prefs
import cn.gxd99999.cinema.ui.TimeFmt
import java.net.URLEncoder
import java.util.Locale
import java.util.concurrent.Executors

@OptIn(UnstableApi::class)
class FeedActivity : AppCompatActivity() {

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    private lateinit var feedRoot: View
    private lateinit var pager: ViewPager2
    private lateinit var emptyBox: View
    private lateinit var tvEmpty: TextView
    private lateinit var tvScopeTitle: TextView
    private lateinit var tvBoost: TextView
    private lateinit var tvHint: TextView

    private var player: ExoPlayer? = null
    private lateinit var sharedPlayerView: PlayerView

    private var availableLibraries: List<LibraryInfo> = emptyList()
    private var selectedLibs: Set<String> = emptySet()
    private var shuffleMode: Boolean = true
    private var currentQuality: String = "original"
    private var subtitlesEnabled: Boolean = true

    private var feedItems: List<FeedEntry> = emptyList()
    private var activePos: Int = -1
    private var baseOffsetMs: Long = 0L
    private var userSeeking: Boolean = false
    private var bottomInsetPx: Int = 0

    private val boundHolders = mutableMapOf<Int, FeedVH>()
    private lateinit var adapter: FeedAdapter

    private val hideHintRunnable = Runnable { tvHint.visibility = View.GONE }
    private val tickRunnable = object : Runnable {
        override fun run() {
            updateActiveProgressUi()
            main.postDelayed(this, 400)
        }
    }

    private fun isTranscodeMode(): Boolean = currentQuality != "original"

    private fun activeEntry(): FeedEntry? = feedItems.getOrNull(activePos)

    private fun totalDurationMs(): Long {
        val entryDur = ((activeEntry()?.duration ?: 0.0) * 1000.0).toLong()
        if (isTranscodeMode()) return entryDur
        val exoDur = player?.duration?.takeIf { it > 0 && it != C.TIME_UNSET } ?: 0L
        return if (exoDur > 0) exoDur else entryDur
    }

    private fun currentAbsPosMs(): Long {
        val raw = player?.currentPosition?.coerceAtLeast(0L) ?: 0L
        return if (isTranscodeMode()) baseOffsetMs + raw else raw
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_feed)

        WindowInsetsControllerCompat(window, window.decorView).apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }

        feedRoot = findViewById(R.id.feed_root)
        pager = findViewById(R.id.feed_pager)
        emptyBox = findViewById(R.id.feed_empty_box)
        tvEmpty = findViewById(R.id.tv_feed_empty)
        tvScopeTitle = findViewById(R.id.tv_feed_scope_title)
        tvBoost = findViewById(R.id.tv_feed_boost)
        tvHint = findViewById(R.id.tv_feed_hint)

        val topBar = findViewById<View>(R.id.feed_top_bar)
        val density = resources.displayMetrics.density
        ViewCompat.setOnApplyWindowInsetsListener(feedRoot) { _, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            topBar.setPadding(
                (14 * density).toInt() + bars.left,
                (10 * density).toInt() + bars.top,
                (14 * density).toInt() + bars.right,
                (10 * density).toInt()
            )
            bottomInsetPx = bars.bottom
            boundHolders.values.forEach { applyBottomInset(it) }
            insets
        }

        selectedLibs = Prefs.getFeedLibraries(this)
        shuffleMode = Prefs.getFeedShuffle(this)
        currentQuality = Prefs.getDefaultPlaybackQuality(this)

        findViewById<View>(R.id.btn_feed_back).setOnClickListener { finish() }
        findViewById<View>(R.id.btn_feed_scope).setOnClickListener { showScopeDialog() }
        findViewById<View>(R.id.btn_feed_empty_scope).setOnClickListener { showScopeDialog() }
        tvScopeTitle.setOnClickListener { showScopeDialog() }

        initSharedPlayer()
        setupPager()
        loadLibrariesAndFeed()
    }

    private fun initSharedPlayer() {
        sharedPlayerView = LayoutInflater.from(this)
            .inflate(R.layout.view_feed_player, null, false) as PlayerView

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
        exo.repeatMode = Player.REPEAT_MODE_ONE

        exo.addListener(object : Player.Listener {
            override fun onRenderedFirstFrame() {
                boundHolders[activePos]?.ivThumb?.visibility = View.GONE
            }

            override fun onPlaybackStateChanged(state: Int) {
                boundHolders[activePos]?.pbLoading?.visibility =
                    if (state == Player.STATE_BUFFERING) View.VISIBLE else View.GONE
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) {
                feedRoot.keepScreenOn = isPlaying
                boundHolders[activePos]?.tvPaused?.visibility =
                    if (!isPlaying && exo.playbackState == Player.STATE_READY) View.VISIBLE else View.GONE
            }

            override fun onPlayerError(error: PlaybackException) {
                boundHolders[activePos]?.pbLoading?.visibility = View.GONE
                showHint("播放失败：${error.errorCodeName}")
            }
        })

        player = exo
        sharedPlayerView.player = exo
    }

    private fun setupPager() {
        adapter = FeedAdapter()
        pager.orientation = ViewPager2.ORIENTATION_VERTICAL
        pager.offscreenPageLimit = 1
        pager.adapter = adapter
        pager.registerOnPageChangeCallback(object : ViewPager2.OnPageChangeCallback() {
            override fun onPageSelected(position: Int) {
                if (position != activePos) {
                    attachAndPlay(position, startPosMs = 0L)
                }
            }
        })
    }

    private fun loadLibrariesAndFeed() {
        io.execute {
            try {
                val (unlocked, libs) = CinemaApi.getLibraries(this)
                if (!unlocked && Prefs.isPrivateUnlocked()) {
                    Prefs.lockPrivate()
                }
                val visibleKeys = libs.map { it.key }.toSet()
                val effectiveSelected = selectedLibs.filter { it in visibleKeys }.toSet()
                val queryLibs = if (selectedLibs.isEmpty()) emptySet() else effectiveSelected

                val items = if (selectedLibs.isNotEmpty() && effectiveSelected.isEmpty()) {
                    emptyList()
                } else {
                    CinemaApi.getFeed(this, libraries = queryLibs, shuffle = shuffleMode)
                }

                main.post {
                    availableLibraries = libs
                    feedItems = items
                    activePos = -1
                    boundHolders.clear()
                    stopCurrentPlayback()
                    adapter.notifyDataSetChanged()
                    updateTopScopeTitle()

                    if (items.isEmpty()) {
                        emptyBox.visibility = View.VISIBLE
                        tvEmpty.text = if (selectedLibs.isNotEmpty() && effectiveSelected.isEmpty() && !Prefs.isPrivateUnlocked()) {
                            "你选择的范围包含私密片库，请先解锁私密库后再刷片"
                        } else {
                            "当前筛选范围内没有可播放视频"
                        }
                    } else {
                        emptyBox.visibility = View.GONE
                        pager.setCurrentItem(0, false)
                        pager.post { attachAndPlay(0, startPosMs = 0L) }
                    }
                }
            } catch (e: Exception) {
                main.post {
                    emptyBox.visibility = View.VISIBLE
                    tvEmpty.text = "加载视频流失败：${e.message}"
                }
            }
        }
    }

    private fun updateTopScopeTitle() {
        val visibleByKey = availableLibraries.associateBy { it.key }
        val scopeName = if (selectedLibs.isEmpty()) {
            "全部"
        } else {
            val names = selectedLibs.mapNotNull { visibleByKey[it]?.label }
            if (names.isEmpty()) "未解锁范围" else names.joinToString(" · ")
        }
        val counter = if (feedItems.isNotEmpty() && activePos >= 0) {
            "  (${activePos + 1}/${feedItems.size})"
        } else ""
        tvScopeTitle.text = "$scopeName$counter"
    }

    private fun stopCurrentPlayback() {
        player?.let {
            it.stop()
            it.clearMediaItems()
        }
        (sharedPlayerView.parent as? ViewGroup)?.removeView(sharedPlayerView)
    }

    private fun attachAndPlay(position: Int, startPosMs: Long) {
        val entry = feedItems.getOrNull(position) ?: return
        val prevHolder = boundHolders[activePos]
        prevHolder?.ivThumb?.visibility = View.VISIBLE
        prevHolder?.pbLoading?.visibility = View.GONE
        prevHolder?.tvPaused?.visibility = View.GONE

        activePos = position
        updateTopScopeTitle()

        val holder = boundHolders[position]
        if (holder == null) {
            pager.postDelayed({ if (activePos == position) attachAndPlay(position, startPosMs) }, 40)
            return
        }

        (sharedPlayerView.parent as? ViewGroup)?.removeView(sharedPlayerView)
        holder.videoContainer.addView(
            sharedPlayerView,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
        )
        holder.ivThumb.visibility = View.VISIBLE
        holder.tvPaused.visibility = View.GONE
        holder.pbLoading.visibility = View.VISIBLE
        refreshHolderButtons(holder)

        val exo = player ?: return
        exo.stop()

        if (!isTranscodeMode()) {
            baseOffsetMs = 0L
            val streamUrl = CinemaApi.fullUrl(this, entry.streamUrl)
            val subConfigs = if (subtitlesEnabled) {
                entry.subtitles
                    .filter { it.source == "external" && it.vttUrl.isNotBlank() }
                    .mapIndexed { idx, sub ->
                        MediaItem.SubtitleConfiguration.Builder(Uri.parse(CinemaApi.fullUrl(this, sub.vttUrl)))
                            .setMimeType(MimeTypes.TEXT_VTT)
                            .setLanguage(sub.language.ifBlank { "zh" })
                            .setLabel(sub.label)
                            .setSelectionFlags(if (idx == 0) C.SELECTION_FLAG_DEFAULT else 0)
                            .build()
                    }
            } else emptyList()

            val mediaItem = MediaItem.Builder()
                .setUri(Uri.parse(streamUrl))
                .setSubtitleConfigurations(subConfigs)
                .build()

            exo.trackSelectionParameters = exo.trackSelectionParameters.buildUpon()
                .setTrackTypeDisabled(C.TRACK_TYPE_TEXT, !subtitlesEnabled)
                .build()
            exo.setMediaItem(mediaItem)
            exo.playbackParameters = PlaybackParameters(1.0f)
            exo.prepare()
            if (startPosMs > 0L) exo.seekTo(startPosMs)
            exo.playWhenReady = true
        } else {
            val safeStartMs = startPosMs.coerceIn(0L, totalDurationMs().coerceAtLeast(1L))
            baseOffsetMs = safeStartMs
            val startSec = safeStartMs / 1000.0

            val params = mutableListOf("quality=$currentQuality")
            if (startSec > 0.5) params.add(String.format(Locale.US, "start=%.2f", startSec))
            val authTk = Prefs.getAuthToken(this)
            if (authTk.isNotBlank()) {
                params.add("at=${URLEncoder.encode(authTk, "UTF-8")}")
            }
            if (Prefs.privateToken.isNotBlank()) {
                params.add("pt=${URLEncoder.encode(Prefs.privateToken, "UTF-8")}")
            }
            val url = "${Prefs.getServerUrl(this)}/api/webstream/${entry.fileId}?${params.joinToString("&")}"

            val subConfigs = mutableListOf<MediaItem.SubtitleConfiguration>()
            if (subtitlesEnabled) {
                val chosenSub = entry.subtitles.firstOrNull { it.source == "external" && it.language == "zh" }
                    ?: entry.subtitles.firstOrNull { it.source == "internal" && it.isText && it.language == "zh" }
                    ?: entry.subtitles.firstOrNull { it.isText }
                if (chosenSub != null && chosenSub.vttUrl.isNotBlank()) {
                    val baseVtt = "${Prefs.getServerUrl(this)}/api/subtitle/${entry.fileId}/${chosenSub.key}.vtt"
                    val sp = mutableListOf<String>()
                    if (startSec > 0.5) sp.add(String.format(Locale.US, "offset=%.2f", startSec))
                    if (authTk.isNotBlank()) {
                        sp.add("at=${URLEncoder.encode(authTk, "UTF-8")}")
                    }
                    if (Prefs.privateToken.isNotBlank()) {
                        sp.add("pt=${URLEncoder.encode(Prefs.privateToken, "UTF-8")}")
                    }
                    val fullVtt = if (sp.isEmpty()) baseVtt else "$baseVtt?${sp.joinToString("&")}"
                    subConfigs.add(
                        MediaItem.SubtitleConfiguration.Builder(Uri.parse(fullVtt))
                            .setMimeType(MimeTypes.TEXT_VTT)
                            .setLanguage(chosenSub.language.ifBlank { "zh" })
                            .setLabel(chosenSub.label)
                            .setSelectionFlags(C.SELECTION_FLAG_DEFAULT)
                            .build()
                    )
                }
            }

            val mediaItem = MediaItem.Builder()
                .setUri(Uri.parse(url))
                .setSubtitleConfigurations(subConfigs)
                .build()

            exo.trackSelectionParameters = exo.trackSelectionParameters.buildUpon()
                .setTrackTypeDisabled(C.TRACK_TYPE_TEXT, !subtitlesEnabled)
                .build()
            exo.setMediaItem(mediaItem)
            exo.playbackParameters = PlaybackParameters(1.0f)
            exo.prepare()
            exo.playWhenReady = true
        }
    }

    private fun seekToAbsMs(targetMs: Long) {
        val dur = totalDurationMs()
        val clamped = if (dur > 0) targetMs.coerceIn(0L, dur) else targetMs.coerceAtLeast(0L)
        if (!isTranscodeMode()) {
            player?.seekTo(clamped)
        } else {
            attachAndPlay(activePos, startPosMs = clamped)
        }
    }

    private fun seekByMs(deltaMs: Long) {
        val dur = totalDurationMs().takeIf { it > 0 } ?: Long.MAX_VALUE
        val target = (currentAbsPosMs() + deltaMs).coerceIn(0L, dur)
        seekToAbsMs(target)
        val sign = if (deltaMs >= 0) "+" else ""
        showHint("${sign}${deltaMs / 1000}s · ${TimeFmt.formatMs(target)}")
    }

    private fun togglePlayPause() {
        val exo = player ?: return
        if (exo.isPlaying) {
            exo.pause()
        } else {
            exo.play()
        }
    }

    private fun updateActiveProgressUi() {
        val holder = boundHolders[activePos] ?: return
        val dur = totalDurationMs()
        val pos = currentAbsPosMs()
        if (!userSeeking && dur > 0) {
            holder.tvPos.text = TimeFmt.formatMs(pos)
            holder.tvDur.text = TimeFmt.formatMs(dur)
            holder.seekBar.progress = ((pos * 1000L) / dur).toInt().coerceIn(0, 1000)
        }
    }

    private fun refreshHolderButtons(holder: FeedVH) {
        holder.btnShuffle.text = if (shuffleMode) "随机" else "最新"
        holder.btnQuality.text = Prefs.qualityLabel(currentQuality)
        holder.btnSub.text = if (subtitlesEnabled) "字幕开" else "字幕关"
        holder.btnSub.setTextColor(
            if (subtitlesEnabled) Color.parseColor("#E5A93C") else Color.parseColor("#9AA4B8")
        )
    }

    private fun showScopeDialog() {
        val libs = availableLibraries
        if (libs.isEmpty()) {
            showPinUnlockDialog()
            return
        }
        val labels = libs.map { lib ->
            (if (lib.isPrivate) "🔒 " else "") + "${lib.label} (${lib.itemCount})"
        }.toTypedArray()
        val checked = BooleanArray(libs.size) { idx ->
            selectedLibs.isEmpty() || libs[idx].key in selectedLibs
        }

        val builder = AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("选择刷片包含的范围")
            .setMultiChoiceItems(labels, checked) { _, which, isChecked ->
                checked[which] = isChecked
            }
            .setPositiveButton("确定应用") { _, _ ->
                val picked = libs.filterIndexed { i, _ -> checked[i] }.map { it.key }.toSet()
                if (picked.isEmpty()) {
                    Toast.makeText(this, "至少选择一个分类", Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                selectedLibs = if (picked.size == libs.size && Prefs.isPrivateUnlocked()) emptySet() else picked
                Prefs.setFeedLibraries(this, selectedLibs)
                showHint("已更新刷片范围")
                loadLibrariesAndFeed()
            }
            .setNegativeButton("取消", null)

        if (!Prefs.isPrivateUnlocked()) {
            builder.setNeutralButton("🔑 解锁私密库") { _, _ ->
                showPinUnlockDialog()
            }
        }
        builder.show()
    }

    private fun showPinUnlockDialog() {
        val input = EditText(this).apply {
            hint = "请输入私密片库 PIN 码"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            setPadding(40, 28, 40, 28)
        }
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("解锁私密片库（FC2 / JAAV）")
            .setView(input)
            .setNegativeButton("取消", null)
            .setPositiveButton("解锁") { _, _ ->
                val pin = input.text.toString().trim()
                if (pin.isNotEmpty()) {
                    io.execute {
                        try {
                            CinemaApi.unlockPrivate(this, pin)
                            main.post {
                                Toast.makeText(this, "私密库已解锁，可勾选 FC2 / JAAV", Toast.LENGTH_SHORT).show()
                                // Reload player DataSource headers with new private token
                                player?.release()
                                player = null
                                initSharedPlayer()
                                loadLibrariesAndFeed()
                            }
                        } catch (e: Exception) {
                            main.post {
                                Toast.makeText(this, e.message ?: "PIN 码错误", Toast.LENGTH_SHORT).show()
                            }
                        }
                    }
                }
            }
            .show()
    }

    private fun showQualityDialog() {
        val keys = arrayOf("original", "720p", "480p", "360p")
        val labels = arrayOf(
            "原画直连（内网推荐）" + if (currentQuality == "original") "  ✓" else "",
            "720P 省流" + if (currentQuality == "720p") "  ✓" else "",
            "480P 极速" + if (currentQuality == "480p") "  ✓" else "",
            "360P 流畅" + if (currentQuality == "360p") "  ✓" else ""
        )
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("切换画质")
            .setItems(labels) { _, which ->
                val chosen = keys[which]
                if (chosen != currentQuality) {
                    val pos = currentAbsPosMs()
                    currentQuality = chosen
                    boundHolders[activePos]?.let { refreshHolderButtons(it) }
                    showHint("画质：${Prefs.qualityLabel(chosen)}")
                    attachAndPlay(activePos, startPosMs = pos)
                }
            }
            .show()
    }

    private fun applyBottomInset(holder: FeedVH) {
        val d = resources.displayMetrics.density
        holder.bottomBox.setPadding(
            (14 * d).toInt(),
            (10 * d).toInt(),
            (14 * d).toInt(),
            (14 * d).toInt() + bottomInsetPx
        )
        val lp = holder.rightActions.layoutParams as FrameLayout.LayoutParams
        lp.bottomMargin = (116 * d).toInt() + bottomInsetPx
        holder.rightActions.layoutParams = lp
    }

    private fun showHint(msg: String) {
        tvHint.text = msg
        tvHint.visibility = View.VISIBLE
        main.removeCallbacks(hideHintRunnable)
        main.postDelayed(hideHintRunnable, 1400)
    }

    override fun onStart() {
        super.onStart()
        main.post(tickRunnable)
    }

    override fun onPause() {
        super.onPause()
        player?.pause()
    }

    override fun onStop() {
        super.onStop()
        main.removeCallbacks(tickRunnable)
        main.removeCallbacks(hideHintRunnable)
    }

    override fun onDestroy() {
        stopCurrentPlayback()
        player?.release()
        player = null
        super.onDestroy()
    }

    inner class FeedVH(v: View) : RecyclerView.ViewHolder(v) {
        val videoContainer: FrameLayout = v.findViewById(R.id.video_container)
        val ivThumb: ImageView = v.findViewById(R.id.iv_feed_thumb)
        val gestureLayer: View = v.findViewById(R.id.gesture_layer)
        val pbLoading: ProgressBar = v.findViewById(R.id.pb_feed_loading)
        val tvPaused: TextView = v.findViewById(R.id.tv_feed_paused)
        val rightActions: View = v.findViewById(R.id.feed_right_actions)
        val bottomBox: View = v.findViewById(R.id.feed_bottom_box)
        val btnShuffle: TextView = v.findViewById(R.id.btn_action_shuffle)
        val btnQuality: TextView = v.findViewById(R.id.btn_action_quality)
        val btnSub: TextView = v.findViewById(R.id.btn_action_sub)
        val btnFullscreen: TextView = v.findViewById(R.id.btn_action_fullscreen)
        val tvLib: TextView = v.findViewById(R.id.tv_item_lib)
        val tvTitle: TextView = v.findViewById(R.id.tv_item_title)
        val tvSub: TextView = v.findViewById(R.id.tv_item_sub)
        val tvPos: TextView = v.findViewById(R.id.tv_feed_pos)
        val tvDur: TextView = v.findViewById(R.id.tv_feed_dur)
        val seekBar: SeekBar = v.findViewById(R.id.sb_feed)
        var boundPos: Int = -1
    }

    inner class FeedAdapter : RecyclerView.Adapter<FeedVH>() {
        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): FeedVH {
            val v = LayoutInflater.from(parent.context).inflate(R.layout.item_feed_page, parent, false)
            return FeedVH(v)
        }

        override fun getItemCount(): Int = feedItems.size

        override fun onBindViewHolder(holder: FeedVH, position: Int) {
            val item = feedItems[position]
            holder.boundPos = position
            boundHolders[position] = holder
            applyBottomInset(holder)

            holder.ivThumb.visibility = View.VISIBLE
            holder.pbLoading.visibility = View.GONE
            holder.tvPaused.visibility = View.GONE
            ImageLoader.load(this@FeedActivity, holder.ivThumb, item.thumbUrl, maxWidth = 720)

            holder.tvLib.text = item.libraryLabel
            holder.tvTitle.text = item.title
            val subParts = mutableListOf<String>()
            if (item.fileCount > 1) subParts.add(item.episodeTitle)
            TimeFmt.resolution(item.width, item.height).takeIf { it.isNotEmpty() }?.let { subParts.add(it) }
            if (item.duration > 0) subParts.add(TimeFmt.formatSec(item.duration))
            holder.tvSub.text = subParts.joinToString(" · ")
            holder.tvPos.text = "00:00"
            holder.tvDur.text = TimeFmt.formatSec(item.duration)
            holder.seekBar.progress = 0
            refreshHolderButtons(holder)

            holder.btnShuffle.setOnClickListener {
                shuffleMode = !shuffleMode
                Prefs.setFeedShuffle(this@FeedActivity, shuffleMode)
                showHint(if (shuffleMode) "已切换为随机刷片" else "已切换为按最新顺序")
                loadLibrariesAndFeed()
            }

            holder.btnQuality.setOnClickListener { showQualityDialog() }

            holder.btnSub.setOnClickListener {
                subtitlesEnabled = !subtitlesEnabled
                refreshHolderButtons(holder)
                showHint(if (subtitlesEnabled) "字幕已开启" else "字幕已关闭")
                val pos = currentAbsPosMs()
                if (!isTranscodeMode()) {
                    player?.let { exo ->
                        exo.trackSelectionParameters = exo.trackSelectionParameters.buildUpon()
                            .setTrackTypeDisabled(C.TRACK_TYPE_TEXT, !subtitlesEnabled)
                            .build()
                    }
                } else {
                    attachAndPlay(activePos, startPosMs = pos)
                }
            }

            holder.btnFullscreen.setOnClickListener {
                val curMs = currentAbsPosMs()
                player?.pause()
                startActivity(
                    Intent(this@FeedActivity, PlayerActivity::class.java)
                        .putExtra("item_id", item.itemId)
                        .putExtra("file_id", item.fileId)
                        .putExtra("start_pos_ms", curMs)
                )
            }

            holder.seekBar.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                    if (fromUser && holder.boundPos == activePos) {
                        val dur = totalDurationMs()
                        holder.tvPos.text = TimeFmt.formatMs(dur * progress / 1000L)
                    }
                }

                override fun onStartTrackingTouch(sb: SeekBar?) {
                    userSeeking = true
                    pager.isUserInputEnabled = false
                }

                override fun onStopTrackingTouch(sb: SeekBar?) {
                    userSeeking = false
                    pager.isUserInputEnabled = true
                    if (holder.boundPos == activePos) {
                        val dur = totalDurationMs()
                        seekToAbsMs(dur * (sb?.progress ?: 0) / 1000L)
                    }
                }
            })

            // Touch gestures: single tap pause/play, double-tap right +10s / left -10s, long-press right 3.0x
            var longPressBoosting = false
            val detector = GestureDetector(this@FeedActivity, object : GestureDetector.SimpleOnGestureListener() {
                override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
                    if (holder.boundPos == activePos) togglePlayPause()
                    return true
                }

                override fun onDoubleTap(e: MotionEvent): Boolean {
                    if (holder.boundPos != activePos) return true
                    val w = holder.gestureLayer.width.coerceAtLeast(1)
                    when {
                        e.x > w * 0.60f -> seekByMs(10_000)
                        e.x < w * 0.40f -> seekByMs(-10_000)
                        else -> togglePlayPause()
                    }
                    return true
                }

                override fun onLongPress(e: MotionEvent) {
                    if (holder.boundPos != activePos) return
                    val w = holder.gestureLayer.width.coerceAtLeast(1)
                    val exo = player ?: return
                    if (e.x >= w * 0.50f) {
                        longPressBoosting = true
                        pager.isUserInputEnabled = false
                        if (!exo.isPlaying) exo.play()
                        exo.playbackParameters = PlaybackParameters(3.0f)
                        tvBoost.visibility = View.VISIBLE
                        holder.gestureLayer.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
                    }
                }
            })

            holder.gestureLayer.setOnTouchListener { _, ev ->
                detector.onTouchEvent(ev)
                if (ev.actionMasked == MotionEvent.ACTION_UP || ev.actionMasked == MotionEvent.ACTION_CANCEL) {
                    if (longPressBoosting) {
                        longPressBoosting = false
                        pager.isUserInputEnabled = true
                        player?.playbackParameters = PlaybackParameters(1.0f)
                        tvBoost.visibility = View.GONE
                    }
                }
                true
            }
        }

        override fun onViewRecycled(holder: FeedVH) {
            if (holder.boundPos >= 0 && boundHolders[holder.boundPos] === holder) {
                boundHolders.remove(holder.boundPos)
            }
            super.onViewRecycled(holder)
        }
    }
}
