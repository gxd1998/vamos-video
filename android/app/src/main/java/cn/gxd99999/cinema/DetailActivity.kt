package cn.gxd99999.cinema

import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.View
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import cn.gxd99999.cinema.data.CinemaApi
import cn.gxd99999.cinema.data.ImageLoader
import cn.gxd99999.cinema.data.MediaItemDetail
import cn.gxd99999.cinema.data.Prefs
import cn.gxd99999.cinema.ui.TimeFmt
import java.util.concurrent.Executors

class DetailActivity : AppCompatActivity() {

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private var itemId: Int = 0
    private var detail: MediaItemDetail? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_detail)
        WindowInsetsControllerCompat(window, window.decorView).apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }
        val root = findViewById<View>(R.id.root_detail)
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }
        itemId = intent.getIntExtra("item_id", 0)
        if (itemId <= 0) {
            finish()
            return
        }
        findViewById<View>(R.id.btn_detail_back).setOnClickListener { finish() }
        findViewById<View>(R.id.btn_detail_play).setOnClickListener {
            detail?.let { launchPlayer(it.summary.id, it.resumeFileId) }
        }
    }

    override fun onResume() {
        super.onResume()
        loadDetail()
    }

    private fun loadDetail() {
        io.execute {
            try {
                val d = CinemaApi.getItemDetail(this, itemId)
                main.post {
                    detail = d
                    bindDetail(d)
                }
            } catch (e: Exception) {
                main.post {
                    Toast.makeText(this, "加载详情失败：${e.message}", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    private fun bindDetail(d: MediaItemDetail) {
        val s = d.summary
        val firstFile = d.files.firstOrNull()
        val resumeFile = d.files.find { it.id == d.resumeFileId } ?: firstFile

        val ivCover = findViewById<ImageView>(R.id.iv_detail_cover)
        val density = resources.displayMetrics.density
        if (s.coverAspect == "wide") {
            ivCover.layoutParams.width = (200 * density).toInt()
            ivCover.layoutParams.height = (120 * density).toInt()
            ivCover.requestLayout()
        }
        ImageLoader.load(this, ivCover, s.coverUrl, maxWidth = 520)

        findViewById<TextView>(R.id.tv_detail_title).text = s.title

        val metaParts = mutableListOf<String>()
        metaParts.add(s.libraryLabel)
        s.year?.let { metaParts.add(it.toString()) }
        s.rating?.let { metaParts.add("★ $it") }
        firstFile?.let { f ->
            TimeFmt.resolution(f.width, f.height).takeIf { it.isNotEmpty() }?.let { metaParts.add(it) }
            if (f.videoCodec.isNotEmpty()) metaParts.add(f.videoCodec.uppercase())
            if (f.audioTracks.size > 1) metaParts.add("${f.audioTracks.size} 音轨")
            if (f.fileSize > 0) metaParts.add(TimeFmt.bytes(f.fileSize))
        }
        findViewById<TextView>(R.id.tv_detail_meta).text = metaParts.joinToString(" · ")
        findViewById<TextView>(R.id.tv_detail_overview).text =
            s.overview.ifBlank { "原生硬解直连播放，支持音轨切换、内封与外挂字幕、多端进度同步。" }

        val btnPlay = findViewById<TextView>(R.id.btn_detail_play)
        btnPlay.text = if (resumeFile != null && resumeFile.positionSec > 5 && !resumeFile.completed) {
            val prefix = if (d.files.size > 1) "▶ 续播 ${resumeFile.episodeTitle} · " else "▶ 继续播放 · "
            prefix + TimeFmt.formatSec(resumeFile.positionSec)
        } else {
            if (d.files.size > 1) "▶ 播放 ${resumeFile?.episodeTitle ?: "第 1 集"}" else "▶ 立即播放"
        }
        if (Prefs.isTvMode(this)) {
            btnPlay.requestFocus()
        }

        findViewById<TextView>(R.id.tv_episodes_header).text =
            if (d.files.size > 1) "选集 / 分段（共 ${d.files.size} 个）" else "视频文件"

        val epBox = findViewById<LinearLayout>(R.id.episodes_container)
        epBox.removeAllViews()
        d.files.forEach { f ->
            val row = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setBackgroundResource(R.drawable.bg_card_focusable)
                isFocusable = true
                isClickable = true
                setPadding((14 * density).toInt(), (12 * density).toInt(), (14 * density).toInt(), (12 * density).toInt())
                val lp = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT
                )
                lp.bottomMargin = (10 * density).toInt()
                layoutParams = lp
            }

            val leftCol = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            }
            val tvTitle = TextView(this).apply {
                text = f.episodeTitle
                setTextColor(Color.parseColor("#F3F4F6"))
                textSize = 15f
                setTypeface(typeface, android.graphics.Typeface.BOLD)
            }
            val infoParts = mutableListOf<String>()
            if (f.duration > 0) infoParts.add(TimeFmt.formatSec(f.duration))
            if (f.subtitles.isNotEmpty()) infoParts.add("${f.subtitles.size} 字幕")
            if (f.percent > 0) infoParts.add("已看 ${f.percent.toInt()}%")
            val tvSub = TextView(this).apply {
                text = infoParts.joinToString(" · ")
                setTextColor(Color.parseColor("#8B95A8"))
                textSize = 12f
            }
            leftCol.addView(tvTitle)
            leftCol.addView(tvSub)

            val tvPlay = TextView(this).apply {
                text = if (f.id == d.resumeFileId && f.positionSec > 5 && !f.completed) "续播 ▶" else "播放 ▶"
                setTextColor(Color.parseColor("#E5A93C"))
                textSize = 14f
                setTypeface(typeface, android.graphics.Typeface.BOLD)
            }

            row.addView(leftCol)
            row.addView(tvPlay)
            row.setOnClickListener { launchPlayer(s.id, f.id) }
            epBox.addView(row)
        }
    }

    private fun launchPlayer(itemId: Int, fileId: Int) {
        startActivity(
            Intent(this, PlayerActivity::class.java)
                .putExtra("item_id", itemId)
                .putExtra("file_id", fileId)
        )
    }
}
