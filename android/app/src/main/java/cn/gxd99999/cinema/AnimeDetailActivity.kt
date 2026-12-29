package cn.gxd99999.cinema

import android.app.AlertDialog
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.HorizontalScrollView
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.recyclerview.widget.GridLayoutManager
import androidx.recyclerview.widget.RecyclerView
import cn.gxd99999.cinema.data.AnimeEpisodeInfo
import cn.gxd99999.cinema.data.AnimeProbedSource
import cn.gxd99999.cinema.data.AnimeSubjectDetail
import cn.gxd99999.cinema.data.CinemaApi
import cn.gxd99999.cinema.data.ImageLoader
import cn.gxd99999.cinema.data.Prefs
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.abs
import kotlin.math.roundToInt

class AnimeDetailActivity : AppCompatActivity() {

    private val io = Executors.newSingleThreadExecutor()
    private val probeIo = Executors.newCachedThreadPool()
    private val main = Handler(Looper.getMainLooper())
    private val probeSerialGen = AtomicInteger(0)

    private var subjectId: Int = 0
    private var tvMode: Boolean = false
    private var detail: AnimeSubjectDetail? = null
    private val probedSources = mutableListOf<AnimeProbedSource>()
    private var probeTotal: Int = 0
    private var activeSourceKey: String = ""
    private var activeRoadIdx: Int = 0
    private var userPickedSource: Boolean = false
    private var lastCustomKeyword: String = ""
    private var includePrivateSources: Boolean = false

    private var epDesc: Boolean = false
    private var epPage: Int = 0
    private var initialPageSynced: Boolean = false
    private var highlightedSort: Double? = null

    private lateinit var tvHeader: TextView
    private lateinit var btnPrivateProbe: TextView
    private lateinit var ivPoster: ImageView
    private lateinit var tvTitle: TextView
    private lateinit var tvMeta: TextView
    private lateinit var tvSummary: TextView
    private lateinit var btnPlay: TextView
    private lateinit var btnFollow: TextView
    private lateinit var btnAutoCache: TextView
    private lateinit var tvSourceStatus: TextView
    private lateinit var sourcesBox: LinearLayout
    private lateinit var roadsBox: LinearLayout
    private lateinit var tvEpsHeader: TextView
    private lateinit var btnEpJump: TextView
    private lateinit var btnEpOrder: TextView
    private lateinit var hsvEpRanges: HorizontalScrollView
    private lateinit var epRangesBox: LinearLayout
    private lateinit var epAdapter: EpisodeAdapter

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        tvMode = Prefs.isTvMode(this)
        subjectId = intent.getIntExtra("subject_id", 0)
        if (subjectId <= 0) {
            finish()
            return
        }
        WindowInsetsControllerCompat(window, window.decorView).apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }
        setContentView(R.layout.activity_anime_detail)
        val root = findViewById<View>(R.id.root_anime_detail)
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }

        tvHeader = findViewById(R.id.tv_ad_header)
        btnPrivateProbe = findViewById(R.id.btn_ad_private_probe)
        ivPoster = findViewById(R.id.iv_ad_poster)
        tvTitle = findViewById(R.id.tv_ad_title)
        tvMeta = findViewById(R.id.tv_ad_meta)
        tvSummary = findViewById(R.id.tv_ad_summary)
        btnPlay = findViewById(R.id.btn_ad_play)
        btnFollow = findViewById(R.id.btn_ad_follow)
        btnAutoCache = findViewById(R.id.btn_ad_autocache)
        tvSourceStatus = findViewById(R.id.tv_ad_source_status)
        sourcesBox = findViewById(R.id.ad_sources_container)
        roadsBox = findViewById(R.id.ad_roads_container)
        tvEpsHeader = findViewById(R.id.tv_ad_eps_header)
        btnEpJump = findViewById(R.id.btn_ad_ep_jump)
        btnEpOrder = findViewById(R.id.btn_ad_ep_order)
        hsvEpRanges = findViewById(R.id.hsv_ad_ep_ranges)
        epRangesBox = findViewById(R.id.ad_ep_ranges_container)

        val rv = findViewById<RecyclerView>(R.id.rv_ad_episodes)
        rv.layoutManager = GridLayoutManager(this, if (tvMode) 6 else 3)
        epAdapter = EpisodeAdapter(
            onClick = { origIdx -> openPlayer(origIdx) },
            onLongClick = { ep -> enqueueSingleCache(ep) }
        )
        rv.adapter = epAdapter

        findViewById<View>(R.id.btn_ad_back).setOnClickListener { finish() }
        findViewById<View>(R.id.btn_ad_rescan_src).setOnClickListener { showCustomKeywordDialog() }
        refreshPrivateProbeBtn()
        btnPrivateProbe.setOnClickListener {
            includePrivateSources = !includePrivateSources
            refreshPrivateProbeBtn()
            probeSources(lastCustomKeyword, refresh = true)
        }
        btnEpJump.setOnClickListener { showJumpEpisodeDialog() }
        btnEpOrder.setOnClickListener {
            epDesc = !epDesc
            epPage = 0
            renderEpisodesSection()
        }
        btnPlay.setOnClickListener {
            val eps = currentEpisodes()
            val rs = detail?.resumeEpSort ?: 1.0
            val idx = eps.indexOfFirst { abs(it.sort - rs) < 0.01 }.coerceAtLeast(0)
            if (eps.isNotEmpty()) openPlayer(idx)
        }
        btnFollow.setOnClickListener { toggleFollow() }
        btnAutoCache.setOnClickListener { toggleAutoCache() }

        loadDetail(probeAfter = true)
    }

    override fun onDestroy() {
        probeSerialGen.incrementAndGet()
        super.onDestroy()
    }

    override fun onResume() {
        super.onResume()
        refreshPrivateProbeBtn()
        if (detail != null) {
            loadDetail(probeAfter = false)
        }
    }

    private fun refreshPrivateProbeBtn() {
        val unlocked = Prefs.privateToken.isNotBlank()
        btnPrivateProbe.visibility = if (unlocked) View.VISIBLE else View.GONE
        if (unlocked) {
            btnPrivateProbe.text = if (includePrivateSources) "🔒 已含私密源" else "🔒 +私密源"
            btnPrivateProbe.setBackgroundResource(if (includePrivateSources) R.drawable.bg_btn_gold else R.drawable.bg_btn_dark)
            btnPrivateProbe.setTextColor(if (includePrivateSources) Color.parseColor("#090B10") else Color.parseColor("#E5E7EB"))
        }
    }

    private fun matchedSources(): List<AnimeProbedSource> =
        probedSources.filter { it.matched && it.roads.isNotEmpty() }.sortedBy { it.priority }

    private fun activeSource(): AnimeProbedSource? =
        matchedSources().find { it.sourceKey == activeSourceKey } ?: matchedSources().firstOrNull()

    private fun currentEpisodes(): List<AnimeEpisodeInfo> {
        val d = detail
        if (d != null && d.episodes.isNotEmpty()) return d.episodes
        val rd = activeSource()?.roads?.getOrNull(activeRoadIdx) ?: return emptyList()
        return rd.episodes.mapIndexed { i, ep ->
            AnimeEpisodeInfo(
                epId = 0, sort = (i + 1).toDouble(), epLabel = "${i + 1}",
                name = ep.name, nameCn = ep.name, airdate = "",
                positionSec = 0.0, durationSec = 0.0, percent = 0.0, completed = false,
                cacheReady = false, cacheStatus = "", cacheProgressPct = 0.0
            )
        }
    }

    private fun loadDetail(probeAfter: Boolean) {
        io.execute {
            try {
                val d = CinemaApi.getAnimeSubjectDetail(this, subjectId)
                main.post {
                    detail = d
                    renderDetail()
                    if (probeAfter) probeSources("")
                }
            } catch (e: Exception) {
                main.post { Toast.makeText(this, "加载详情失败：${e.message}", Toast.LENGTH_LONG).show() }
            }
        }
    }

    private fun renderDetail() {
        val d = detail ?: return
        tvHeader.text = d.title
        tvTitle.text = d.title
        ImageLoader.load(this, ivPoster, d.coverUrl, maxWidth = 360)
        val metaParts = buildList {
            if (d.score != null) add("★ ${d.score}")
            if (d.rank != null) add("Bangumi #${d.rank}")
            if (d.airDate.isNotBlank()) add(d.airDate)
            if (d.totalEpisodes > 0) add("共 ${d.totalEpisodes} 集")
        }
        tvMeta.text = metaParts.joinToString(" · ")
        tvSummary.text = d.summary.ifBlank { "暂无简介" }

        btnFollow.text = if (d.followed) "♥ 已追番" else "♡ 追番"
        btnAutoCache.visibility = if (d.followed) View.VISIBLE else View.GONE
        btnAutoCache.text = if (d.autoCache) "⚡ 自动缓存：开" else "⚡ 自动缓存：关"

        val eps = currentEpisodes()
        val resEp = eps.find { abs(it.sort - d.resumeEpSort) < 0.01 }
        btnPlay.text = if (resEp != null && resEp.positionSec > 5) {
            "▶ 继续第 ${resEp.epLabel} 集"
        } else {
            "▶ 播放第 ${resEp?.epLabel ?: "1"} 集"
        }
        if (!initialPageSynced && eps.isNotEmpty()) {
            initialPageSynced = true
            syncPageToSort(d.resumeEpSort)
        }
        renderEpisodesSection()
    }

    private fun orderedEpisodesWithIndex(): List<Pair<Int, AnimeEpisodeInfo>> {
        val base = currentEpisodes().mapIndexed { idx, ep -> idx to ep }
        return if (epDesc) base.reversed() else base
    }

    private fun pageSizeFor(total: Int): Int = when {
        total <= 60 -> total.coerceAtLeast(1)
        total <= 300 -> 50
        else -> 100
    }

    private fun syncPageToSort(targetSort: Double) {
        val ordered = orderedEpisodesWithIndex()
        if (ordered.size <= 60) {
            epPage = 0
            return
        }
        val pos = ordered.indexOfFirst { abs(it.second.sort - targetSort) < 0.01 }
        epPage = if (pos >= 0) pos / pageSizeFor(ordered.size) else 0
    }

    private fun renderEpisodesSection() {
        val ordered = orderedEpisodesWithIndex()
        val total = ordered.size
        tvEpsHeader.text = "选集 ($total) · 长按缓存"
        btnEpOrder.visibility = if (total > 1) View.VISIBLE else View.GONE
        btnEpOrder.text = if (epDesc) "↓ 倒序" else "↑ 正序"

        val needsPaging = total > 60
        btnEpJump.visibility = if (needsPaging) View.VISIBLE else View.GONE
        hsvEpRanges.visibility = if (needsPaging) View.VISIBLE else View.GONE

        if (!needsPaging) {
            epAdapter.submit(ordered, highlightedSort)
            return
        }

        val pageSize = pageSizeFor(total)
        val totalPages = ((total + pageSize - 1) / pageSize).coerceAtLeast(1)
        if (epPage !in 0 until totalPages) epPage = 0

        epRangesBox.removeAllViews()
        val d = resources.displayMetrics.density
        for (p in 0 until totalPages) {
            val s = p * pageSize
            val e = (s + pageSize).coerceAtMost(total)
            val firstLbl = ordered[s].second.epLabel
            val lastLbl = ordered[e - 1].second.epLabel
            val lbl = if (firstLbl == lastLbl) firstLbl else "$firstLbl-$lastLbl"
            val tv = TextView(this).apply {
                text = lbl
                textSize = 12f
                isFocusable = true
                setPadding((11 * d).toInt(), (5 * d).toInt(), (11 * d).toInt(), (5 * d).toInt())
                val sel = p == epPage
                setBackgroundResource(if (sel) R.drawable.bg_btn_gold else R.drawable.bg_btn_dark)
                setTextColor(if (sel) Color.parseColor("#090B10") else Color.parseColor("#CBD5E1"))
                val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT)
                lp.marginEnd = (6 * d).toInt()
                layoutParams = lp
                setOnClickListener {
                    epPage = p
                    highlightedSort = null
                    renderEpisodesSection()
                }
            }
            epRangesBox.addView(tv)
        }

        val start = epPage * pageSize
        val end = (start + pageSize).coerceAtMost(total)
        epAdapter.submit(ordered.subList(start, end), highlightedSort)
    }

    private fun showJumpEpisodeDialog() {
        val input = EditText(this).apply {
            hint = "输入集数（如 1085）"
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            setPadding(40, 28, 40, 28)
        }
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("快速跳转到指定集")
            .setView(input)
            .setNegativeButton("取消", null)
            .setPositiveButton("定位") { _, _ ->
                val target = input.text.toString().trim().toDoubleOrNull()
                if (target == null) return@setPositiveButton
                val ordered = orderedEpisodesWithIndex()
                val pos = ordered.indexOfFirst { abs(it.second.sort - target) < 0.01 }
                if (pos < 0) {
                    Toast.makeText(this, "未找到第 ${input.text} 集", Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                epPage = pos / pageSizeFor(ordered.size)
                highlightedSort = ordered[pos].second.sort
                renderEpisodesSection()
            }
            .show()
    }

    private fun probeSources(customKw: String, refresh: Boolean = false) {
        val serial = probeSerialGen.incrementAndGet()
        lastCustomKeyword = customKw
        probedSources.clear()
        probeTotal = 0
        activeSourceKey = ""
        activeRoadIdx = 0
        userPickedSource = false
        renderSourceChips()
        tvSourceStatus.text = "正在并发探测可用播放源..."

        probeIo.execute {
            try {
                CinemaApi.probeAnimeSubjectSourcesStream(
                    this,
                    subjectId = subjectId,
                    keyword = customKw,
                    includePrivate = includePrivateSources,
                    refresh = refresh,
                    isCancelled = { probeSerialGen.get() != serial || isFinishing },
                    onMeta = { total ->
                        main.post {
                            if (probeSerialGen.get() != serial) return@post
                            probeTotal = total
                            tvSourceStatus.text = "正在并发探测播放源 (0 / $probeTotal)..."
                        }
                    },
                    onSource = { src ->
                        main.post {
                            if (probeSerialGen.get() != serial) return@post
                            probedSources.add(src)
                            val matched = matchedSources()
                            if (src.matched && src.roads.isNotEmpty()) {
                                val pref = detail?.preferredSourceKey.orEmpty()
                                if (!userPickedSource) {
                                    val curObj = matched.find { it.sourceKey == activeSourceKey }
                                    val curIsPref = pref.isNotBlank() && curObj?.sourceKey == pref
                                    val srcIsPref = pref.isNotBlank() && src.sourceKey == pref
                                    val higherPrio = curObj == null || src.priority < curObj.priority
                                    if (srcIsPref || (!curIsPref && higherPrio)) {
                                        activeSourceKey = src.sourceKey
                                        activeRoadIdx = 0
                                    }
                                }
                                renderSourceChips()
                                if (detail?.episodes.isNullOrEmpty()) {
                                    renderEpisodesSection()
                                }
                            }
                            val progressTxt = if (probeTotal > 0) " (${probedSources.size} / $probeTotal)" else ""
                            val hitTxt = if (matched.isNotEmpty()) " · 已命中 ${matched.size} 个" else ""
                            tvSourceStatus.text = "正在并发探测播放源$progressTxt$hitTxt"
                        }
                    }
                )
                main.post {
                    if (probeSerialGen.get() != serial) return@post
                    val matched = matchedSources()
                    tvSourceStatus.text = if (matched.isNotEmpty()) {
                        "匹配成功 ${matched.size} / ${probedSources.size} 个播放源"
                    } else {
                        "未自动匹配到可用源，可点右上「换词搜源」尝试简称"
                    }
                    renderSourceChips()
                    if (detail?.episodes.isNullOrEmpty()) {
                        renderEpisodesSection()
                    }
                }
            } catch (e: Exception) {
                main.post {
                    if (probeSerialGen.get() != serial) return@post
                    tvSourceStatus.text = "探测播放源失败：${e.message}"
                }
            }
        }
    }

    private fun renderSourceChips() {
        sourcesBox.removeAllViews()
        roadsBox.removeAllViews()
        val d = resources.displayMetrics.density
        val matched = matchedSources()
        matched.forEach { src ->
            val tv = TextView(this).apply {
                val epCnt = src.roads.firstOrNull()?.episodes?.size ?: 0
                text = "${src.sourceName} (${epCnt}集)"
                textSize = 12f
                isFocusable = true
                setPadding((12 * d).toInt(), (6 * d).toInt(), (12 * d).toInt(), (6 * d).toInt())
                val sel = src.sourceKey == activeSourceKey
                setBackgroundResource(if (sel) R.drawable.bg_btn_gold else R.drawable.bg_btn_dark)
                setTextColor(if (sel) Color.parseColor("#090B10") else Color.parseColor("#E5E7EB"))
                val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT)
                lp.marginEnd = (8 * d).toInt()
                layoutParams = lp
                setOnClickListener {
                    userPickedSource = true
                    activeSourceKey = src.sourceKey
                    activeRoadIdx = 0
                    renderSourceChips()
                }
            }
            sourcesBox.addView(tv)
        }

        val cur = activeSource() ?: return
        cur.roads.forEachIndexed { idx, rd ->
            val tv = TextView(this).apply {
                text = "${rd.name} (${rd.episodes.size})"
                textSize = 12f
                isFocusable = true
                setPadding((11 * d).toInt(), (5 * d).toInt(), (11 * d).toInt(), (5 * d).toInt())
                val sel = idx == activeRoadIdx
                setBackgroundResource(if (sel) R.drawable.bg_btn_gold else R.drawable.bg_btn_dark)
                setTextColor(if (sel) Color.parseColor("#090B10") else Color.parseColor("#CBD5E1"))
                val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT)
                lp.marginEnd = (6 * d).toInt()
                layoutParams = lp
                setOnClickListener {
                    activeRoadIdx = idx
                    renderSourceChips()
                }
            }
            roadsBox.addView(tv)
        }
    }

    private fun toggleFollow() {
        val d = detail ?: return
        io.execute {
            try {
                if (d.followed) {
                    CinemaApi.deleteAnimeFollow(this, d.subjectId)
                    main.post {
                        detail = d.copy(followed = false, autoCache = false)
                        renderDetail()
                        Toast.makeText(this, "已取消追番", Toast.LENGTH_SHORT).show()
                    }
                } else {
                    CinemaApi.upsertAnimeFollow(this, d, autoCache = false, preferredSourceKey = activeSourceKey)
                    main.post {
                        detail = d.copy(followed = true)
                        renderDetail()
                        Toast.makeText(this, "已加入我的追番", Toast.LENGTH_SHORT).show()
                    }
                }
            } catch (e: Exception) {
                main.post { Toast.makeText(this, e.message, Toast.LENGTH_SHORT).show() }
            }
        }
    }

    private fun toggleAutoCache() {
        val d = detail ?: return
        val next = !d.autoCache
        io.execute {
            try {
                CinemaApi.upsertAnimeFollow(this, d, autoCache = next, preferredSourceKey = activeSourceKey)
                main.post {
                    detail = d.copy(autoCache = next)
                    renderDetail()
                    Toast.makeText(this, if (next) "已开启新集自动缓存" else "已关闭自动缓存", Toast.LENGTH_SHORT).show()
                }
            } catch (e: Exception) {
                main.post { Toast.makeText(this, e.message, Toast.LENGTH_SHORT).show() }
            }
        }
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
        return rd.episodes.getOrNull(idx)?.url ?: ""
    }

    private fun enqueueSingleCache(ep: AnimeEpisodeInfo) {
        val d = detail ?: return
        if (ep.cacheReady) {
            Toast.makeText(this, "第 ${ep.epLabel} 集已缓存在服务器本地", Toast.LENGTH_SHORT).show()
            return
        }
        val epUrl = matchEpisodeUrl(ep.sort)
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("缓存到服务器")
            .setMessage("将《${d.title}》第 ${ep.epLabel} 集后台下载到服务器 /data/vamos-cinema/AnimeFlow？")
            .setNegativeButton("取消", null)
            .setPositiveButton("加入缓存") { _, _ ->
                io.execute {
                    try {
                        CinemaApi.enqueueAnimeCache(
                            this,
                            subjectId = d.subjectId,
                            subjectTitle = d.title,
                            sourceKey = activeSourceKey,
                            epSort = ep.sort,
                            epTitle = ep.nameCn.ifBlank { ep.name.ifBlank { "第${ep.epLabel}集" } },
                            episodeUrl = epUrl
                        )
                        main.post {
                            Toast.makeText(this, "第 ${ep.epLabel} 集已加入服务器缓存队列", Toast.LENGTH_SHORT).show()
                            loadDetail(probeAfter = false)
                        }
                    } catch (e: Exception) {
                        main.post { Toast.makeText(this, e.message, Toast.LENGTH_SHORT).show() }
                    }
                }
            }
            .show()
    }

    private fun showCustomKeywordDialog() {
        val input = EditText(this).apply {
            setText(detail?.titleCn?.ifBlank { detail?.title ?: "" } ?: "")
            hint = "输入简称（如去掉季数）"
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            setPadding(40, 28, 40, 28)
        }
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("换关键词重新搜源")
            .setView(input)
            .setNegativeButton("取消", null)
            .setPositiveButton("重新探测") { _, _ ->
                probeSources(input.text.toString().trim(), refresh = true)
            }
            .show()
    }

    private fun openPlayer(epIdx: Int) {
        val d = detail ?: return
        val eps = currentEpisodes()
        val ep = eps.getOrNull(epIdx) ?: return
        if (!ep.cacheReady && matchedSources().isEmpty()) {
            Toast.makeText(this, "正在探测播放源或暂无可用源，请稍候重试", Toast.LENGTH_SHORT).show()
            return
        }
        AnimePlaySession.set(
            subjectId = d.subjectId,
            subjectTitle = d.title,
            coverUrl = d.coverUrl,
            episodes = eps,
            initialIndex = epIdx,
            probedSources = probedSources.toList(),
            sourceKey = activeSourceKey,
            roadIdx = activeRoadIdx
        )
        startActivity(Intent(this, AnimePlayerActivity::class.java))
    }

    private class EpisodeAdapter(
        private val onClick: (Int) -> Unit,
        private val onLongClick: (AnimeEpisodeInfo) -> Unit
    ) : RecyclerView.Adapter<EpisodeAdapter.VH>() {

        private var list: List<Pair<Int, AnimeEpisodeInfo>> = emptyList()
        private var highlightSort: Double? = null

        fun submit(items: List<Pair<Int, AnimeEpisodeInfo>>, highlight: Double? = null) {
            list = items
            highlightSort = highlight
            notifyDataSetChanged()
        }

        class VH(val tv: TextView) : RecyclerView.ViewHolder(tv)

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
            val d = parent.context.resources.displayMetrics.density
            val tv = TextView(parent.context).apply {
                isFocusable = true
                gravity = Gravity.CENTER
                textSize = 13f
                setPadding((8 * d).toInt(), (12 * d).toInt(), (8 * d).toInt(), (12 * d).toInt())
                val lp = ViewGroup.MarginLayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                lp.setMargins((4 * d).toInt(), (4 * d).toInt(), (4 * d).toInt(), (4 * d).toInt())
                layoutParams = lp
            }
            return VH(tv)
        }

        override fun getItemCount(): Int = list.size

        override fun onBindViewHolder(holder: VH, position: Int) {
            val (origIdx, ep) = list[position]
            val isHighlighted = highlightSort != null && abs(highlightSort!! - ep.sort) < 0.01
            val tag = when {
                ep.cacheReady -> "\n本地"
                ep.cacheStatus in listOf("pending", "resolving", "downloading") -> "\n缓存 ${ep.cacheProgressPct.toInt()}%"
                ep.percent > 5 && !ep.completed -> "\n${ep.percent.toInt()}%"
                ep.completed -> "\n已看"
                else -> ""
            }
            holder.tv.text = "第 ${ep.epLabel} 集$tag"
            holder.tv.setBackgroundResource(if (isHighlighted) R.drawable.bg_btn_gold else R.drawable.bg_btn_dark)
            holder.tv.setTextColor(
                when {
                    isHighlighted -> Color.parseColor("#090B10")
                    ep.cacheReady -> Color.parseColor("#86EFAC")
                    ep.completed -> Color.parseColor("#8B95A8")
                    else -> Color.parseColor("#F3F4F6")
                }
            )
            holder.tv.setOnClickListener { onClick(origIdx) }
            holder.tv.setOnLongClickListener {
                onLongClick(ep)
                true
            }
        }
    }
}
