package cn.gxd99999.cinema

import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.annotation.OptIn
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.hls.HlsMediaSource
import androidx.media3.ui.PlayerView
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import cn.gxd99999.cinema.data.CinemaApi
import cn.gxd99999.cinema.data.LiveChannel
import cn.gxd99999.cinema.data.Prefs
import java.util.concurrent.Executors

@OptIn(UnstableApi::class)
class LiveTvActivity : AppCompatActivity() {

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    private var player: ExoPlayer? = null
    private lateinit var dataSourceFactory: DefaultHttpDataSource.Factory
    private lateinit var playerView: PlayerView
    private lateinit var pbLoading: ProgressBar
    private lateinit var osdBanner: View
    private lateinit var tvOsdChannel: TextView
    private lateinit var tvOsdLine: TextView
    private lateinit var hudBottom: View
    private lateinit var tvHudTitle: TextView
    private lateinit var btnLine: TextView
    private lateinit var drawer: View
    private lateinit var rvChannels: RecyclerView

    private var channels: List<LiveChannel> = emptyList()
    private var activeIndex: Int = 0
    private var activeSourceIndex: Int = 0
    private var consecutiveFailures: Int = 0

    private lateinit var channelAdapter: ChannelAdapter

    private val hideOsdRunnable = Runnable { osdBanner.visibility = View.GONE }
    private val hideHudRunnable = Runnable { hudBottom.visibility = View.GONE }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_live_tv)
        enterImmersive()

        playerView = findViewById(R.id.live_player_view)
        pbLoading = findViewById(R.id.pb_live_loading)
        osdBanner = findViewById(R.id.live_osd_banner)
        tvOsdChannel = findViewById(R.id.tv_osd_channel)
        tvOsdLine = findViewById(R.id.tv_osd_line)
        hudBottom = findViewById(R.id.live_hud_bottom)
        tvHudTitle = findViewById(R.id.tv_live_hud_title)
        btnLine = findViewById(R.id.btn_live_line)
        drawer = findViewById(R.id.live_drawer)
        rvChannels = findViewById(R.id.rv_live_channels)

        initPlayer()
        setupControls()
        loadChannels()
    }

    private fun enterImmersive() {
        WindowCompat.setDecorFitsSystemWindows(window, false)
        val controller = WindowInsetsControllerCompat(window, window.decorView)
        controller.hide(WindowInsetsCompat.Type.systemBars())
        controller.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
    }

    private fun initPlayer() {
        dataSourceFactory = DefaultHttpDataSource.Factory()
            .setUserAgent("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
            .setConnectTimeoutMs(10_000)
            .setReadTimeoutMs(15_000)
            .setAllowCrossProtocolRedirects(true)

        val renderersFactory = DefaultRenderersFactory(this)
            .setExtensionRendererMode(DefaultRenderersFactory.EXTENSION_RENDERER_MODE_ON)

        val exo = ExoPlayer.Builder(this, renderersFactory).build()
        exo.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(state: Int) {
                pbLoading.visibility = if (state == Player.STATE_BUFFERING) View.VISIBLE else View.GONE
                if (state == Player.STATE_READY) {
                    consecutiveFailures = 0
                }
            }

            override fun onPlayerError(error: PlaybackException) {
                tryNextBackupSource("线路 ${activeSourceIndex + 1} 加载失败")
            }
        })
        player = exo
        playerView.player = exo
    }

    private fun setupControls() {
        playerView.setOnClickListener {
            if (drawer.visibility == View.VISIBLE) {
                setDrawerOpen(false)
            } else {
                val show = hudBottom.visibility != View.VISIBLE
                setHudVisible(show)
            }
        }

        findViewById<View>(R.id.btn_live_back).setOnClickListener { finish() }
        findViewById<View>(R.id.btn_live_channels).setOnClickListener {
            setHudVisible(false)
            setDrawerOpen(true)
        }
        findViewById<View>(R.id.btn_drawer_close).setOnClickListener { setDrawerOpen(false) }
        findViewById<View>(R.id.btn_live_prev).setOnClickListener { zap(-1) }
        findViewById<View>(R.id.btn_live_next).setOnClickListener { zap(1) }
        btnLine.setOnClickListener { cycleLine() }

        rvChannels.layoutManager = LinearLayoutManager(this)
        channelAdapter = ChannelAdapter()
        rvChannels.adapter = channelAdapter
    }

    private fun loadChannels() {
        pbLoading.visibility = View.VISIBLE
        io.execute {
            try {
                val list = CinemaApi.getLiveChannels(this)
                main.post {
                    channels = list
                    channelAdapter.notifyDataSetChanged()
                    if (list.isEmpty()) {
                        pbLoading.visibility = View.GONE
                        Toast.makeText(this, "暂无直播频道，请在网页端导入 M3U 直播源", Toast.LENGTH_LONG).show()
                        finish()
                    } else {
                        val lastId = Prefs.getLastLiveChannelId(this)
                        val startIdx = list.indexOfFirst { it.id == lastId }.let { if (it >= 0) it else 0 }
                        playChannel(startIdx, 0)
                    }
                }
            } catch (e: Exception) {
                main.post {
                    pbLoading.visibility = View.GONE
                    Toast.makeText(this, "加载直播频道失败：${e.message}", Toast.LENGTH_LONG).show()
                    finish()
                }
            }
        }
    }

    private fun playChannel(chIndex: Int, sourceIndex: Int, note: String = "") {
        val ch = channels.getOrNull(chIndex) ?: return
        if (ch.sources.isEmpty()) return

        activeIndex = chIndex
        activeSourceIndex = sourceIndex.coerceIn(0, ch.sources.size - 1)
        Prefs.setLastLiveChannelId(this, ch.id)
        channelAdapter.notifyDataSetChanged()

        val url = ch.sources[activeSourceIndex]
        val lineInfo = "线路 ${activeSourceIndex + 1}/${ch.sources.size}" + if (note.isNotEmpty()) " · $note" else ""
        val numStr = String.format("%02d", ch.id)

        tvHudTitle.text = "$numStr  ${ch.name}  ($lineInfo)"
        btnLine.text = "⇄ 线路 ${activeSourceIndex + 1}/${ch.sources.size}"
        showOsd("$numStr  ${ch.name}", lineInfo)

        pbLoading.visibility = View.VISIBLE
        val exo = player ?: return
        val mediaItem = MediaItem.Builder()
            .setUri(Uri.parse(url))
            .setMimeType(MimeTypes.APPLICATION_M3U8)
            .build()
        val source = HlsMediaSource.Factory(dataSourceFactory)
            .setAllowChunklessPreparation(true)
            .createMediaSource(mediaItem)

        exo.stop()
        exo.setMediaSource(source)
        exo.prepare()
        exo.playWhenReady = true
    }

    private fun tryNextBackupSource(reason: String) {
        val ch = channels.getOrNull(activeIndex) ?: return
        consecutiveFailures++
        if (consecutiveFailures < ch.sources.size) {
            val nextSrc = (activeSourceIndex + 1) % ch.sources.size
            playChannel(activeIndex, nextSrc, note = "$reason，已自动切换")
        } else {
            pbLoading.visibility = View.GONE
            showOsd(ch.name, "所有备用线路暂不可用，请按上下键换台")
        }
    }

    private fun zap(delta: Int) {
        if (channels.isEmpty()) return
        consecutiveFailures = 0
        val nextIdx = (activeIndex + delta + channels.size) % channels.size
        playChannel(nextIdx, 0)
    }

    private fun cycleLine() {
        val ch = channels.getOrNull(activeIndex) ?: return
        if (ch.sources.size <= 1) {
            showOsd(ch.name, "当前频道仅 1 条线路")
            return
        }
        consecutiveFailures = 0
        val nextSrc = (activeSourceIndex + 1) % ch.sources.size
        playChannel(activeIndex, nextSrc, note = "手动切线")
    }

    private fun showOsd(title: String, sub: String) {
        tvOsdChannel.text = title
        tvOsdLine.text = sub
        osdBanner.visibility = View.VISIBLE
        main.removeCallbacks(hideOsdRunnable)
        main.postDelayed(hideOsdRunnable, 3200)
    }

    private fun setHudVisible(visible: Boolean) {
        hudBottom.visibility = if (visible) View.VISIBLE else View.GONE
        main.removeCallbacks(hideHudRunnable)
        if (visible) {
            main.postDelayed(hideHudRunnable, 5000)
        }
    }

    private fun setDrawerOpen(open: Boolean) {
        drawer.visibility = if (open) View.VISIBLE else View.GONE
        if (open) {
            setHudVisible(false)
            rvChannels.scrollToPosition(activeIndex)
            rvChannels.post {
                rvChannels.findViewHolderForAdapterPosition(activeIndex)?.itemView?.requestFocus()
            }
        }
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (event.action == KeyEvent.ACTION_DOWN) {
            val drawerOpen = drawer.visibility == View.VISIBLE
            when (event.keyCode) {
                KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_CHANNEL_UP -> {
                    if (!drawerOpen) {
                        zap(-1)
                        return true
                    }
                }
                KeyEvent.KEYCODE_DPAD_DOWN, KeyEvent.KEYCODE_CHANNEL_DOWN -> {
                    if (!drawerOpen) {
                        zap(1)
                        return true
                    }
                }
                KeyEvent.KEYCODE_DPAD_LEFT -> {
                    if (!drawerOpen) {
                        setDrawerOpen(true)
                        return true
                    }
                }
                KeyEvent.KEYCODE_DPAD_RIGHT -> {
                    if (drawerOpen) {
                        setDrawerOpen(false)
                        return true
                    } else if (hudBottom.visibility != View.VISIBLE) {
                        cycleLine()
                        return true
                    }
                }
                KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER -> {
                    if (!drawerOpen && hudBottom.visibility != View.VISIBLE) {
                        setDrawerOpen(true)
                        return true
                    }
                }
                KeyEvent.KEYCODE_MENU -> {
                    if (drawerOpen) setDrawerOpen(false)
                    else setHudVisible(hudBottom.visibility != View.VISIBLE)
                    return true
                }
                KeyEvent.KEYCODE_BACK -> {
                    when {
                        drawerOpen -> {
                            setDrawerOpen(false)
                            return true
                        }
                        hudBottom.visibility == View.VISIBLE -> {
                            setHudVisible(false)
                            return true
                        }
                        else -> {
                            finish()
                            return true
                        }
                    }
                }
            }
        }
        return super.dispatchKeyEvent(event)
    }

    override fun onPause() {
        super.onPause()
        player?.pause()
    }

    override fun onResume() {
        super.onResume()
        player?.play()
    }

    override fun onDestroy() {
        main.removeCallbacks(hideOsdRunnable)
        main.removeCallbacks(hideHudRunnable)
        player?.release()
        player = null
        super.onDestroy()
    }

    inner class ChannelVH(val row: LinearLayout, val tvNum: TextView, val tvName: TextView, val tvMeta: TextView) :
        RecyclerView.ViewHolder(row)

    inner class ChannelAdapter : RecyclerView.Adapter<ChannelVH>() {
        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): ChannelVH {
            val d = parent.resources.displayMetrics.density
            val row = LinearLayout(parent.context).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setBackgroundResource(R.drawable.bg_nav_focusable)
                isFocusable = true
                isClickable = true
                setPadding((12 * d).toInt(), (10 * d).toInt(), (12 * d).toInt(), (10 * d).toInt())
                layoutParams = RecyclerView.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT
                ).apply { bottomMargin = (4 * d).toInt() }
            }
            val tvNum = TextView(parent.context).apply {
                textSize = 13f
                setTypeface(typeface, android.graphics.Typeface.BOLD)
                layoutParams = LinearLayout.LayoutParams((28 * d).toInt(), ViewGroup.LayoutParams.WRAP_CONTENT)
            }
            val col = LinearLayout(parent.context).apply {
                orientation = LinearLayout.VERTICAL
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
            }
            val tvName = TextView(parent.context).apply {
                textSize = 15f
                setTypeface(typeface, android.graphics.Typeface.BOLD)
                maxLines = 1
            }
            val tvMeta = TextView(parent.context).apply {
                textSize = 11f
            }
            col.addView(tvName)
            col.addView(tvMeta)
            row.addView(tvNum)
            row.addView(col)
            return ChannelVH(row, tvNum, tvName, tvMeta)
        }

        override fun getItemCount(): Int = channels.size

        override fun onBindViewHolder(holder: ChannelVH, position: Int) {
            val ch = channels[position]
            val selected = position == activeIndex
            holder.row.isSelected = selected
            holder.tvNum.text = String.format("%02d", ch.id)
            holder.tvName.text = ch.name
            holder.tvMeta.text = "${ch.group} · ${ch.sources.size} 条线路" + if (selected) " · 播放中" else ""

            val applyColors = { focused: Boolean ->
                if (focused) {
                    holder.tvNum.setTextColor(Color.parseColor("#090B10"))
                    holder.tvName.setTextColor(Color.parseColor("#090B10"))
                    holder.tvMeta.setTextColor(Color.parseColor("#2B2B2B"))
                } else if (selected) {
                    holder.tvNum.setTextColor(Color.parseColor("#E5A93C"))
                    holder.tvName.setTextColor(Color.parseColor("#E5A93C"))
                    holder.tvMeta.setTextColor(Color.parseColor("#D1D5DB"))
                } else {
                    holder.tvNum.setTextColor(Color.parseColor("#8B95A8"))
                    holder.tvName.setTextColor(Color.parseColor("#F3F4F6"))
                    holder.tvMeta.setTextColor(Color.parseColor("#8B95A8"))
                }
            }
            applyColors(holder.row.hasFocus())
            holder.row.setOnFocusChangeListener { _, hasFocus -> applyColors(hasFocus) }
            holder.row.setOnClickListener {
                consecutiveFailures = 0
                playChannel(position, 0)
                setDrawerOpen(false)
            }
        }
    }
}
