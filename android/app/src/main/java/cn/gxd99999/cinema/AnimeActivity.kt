package cn.gxd99999.cinema

import android.app.AlertDialog
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.recyclerview.widget.GridLayoutManager
import androidx.recyclerview.widget.RecyclerView
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout
import cn.gxd99999.cinema.data.AnimeCalendarDay
import cn.gxd99999.cinema.data.AnimeEpisodeInfo
import cn.gxd99999.cinema.data.AnimeProbedSource
import cn.gxd99999.cinema.data.AnimeSubjectCard
import cn.gxd99999.cinema.data.CinemaApi
import cn.gxd99999.cinema.data.ImageLoader
import cn.gxd99999.cinema.data.Prefs
import java.util.Calendar
import java.util.concurrent.Executors

class AnimeActivity : AppCompatActivity() {

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    private var tvMode: Boolean = false
    private var activeTab: String = "calendar" // calendar | follows | history | heat | rank | search
    private var calendarDays: List<AnimeCalendarDay> = emptyList()
    private var activeWeekday: Int = todayWeekday()

    private lateinit var swipe: SwipeRefreshLayout
    private lateinit var tvStatus: TextView
    private lateinit var etSearch: EditText
    private lateinit var tabsBox: LinearLayout
    private lateinit var weekdaysScroll: View
    private lateinit var weekdaysBox: LinearLayout
    private lateinit var adapter: AnimeGridAdapter

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        tvMode = Prefs.isTvMode(this)
        WindowInsetsControllerCompat(window, window.decorView).apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }
        setContentView(R.layout.activity_anime)
        val root = findViewById<View>(R.id.root_anime)
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }

        swipe = findViewById(R.id.swipe_anime)
        swipe.setColorSchemeColors(Color.parseColor("#E5A93C"))
        swipe.setProgressBackgroundColorSchemeColor(Color.parseColor("#181E2C"))
        swipe.setOnRefreshListener { loadCurrentTab() }

        tvStatus = findViewById(R.id.tv_anime_status)
        etSearch = findViewById(R.id.et_anime_search)
        tabsBox = findViewById(R.id.anime_tabs_container)
        weekdaysScroll = findViewById(R.id.hsv_anime_weekdays)
        weekdaysBox = findViewById(R.id.anime_weekdays_container)

        val rv = findViewById<RecyclerView>(R.id.rv_anime_grid)
        rv.layoutManager = GridLayoutManager(this, if (tvMode) 4 else 2)
        adapter = AnimeGridAdapter(
            isTv = tvMode,
            onClick = { card ->
                if (card.kind == "local" && card.localItemId > 0) {
                    startActivity(
                        Intent(this, DetailActivity::class.java)
                            .putExtra("item_id", card.localItemId)
                    )
                } else if (card.subjectId > 0) {
                    startActivity(
                        Intent(this, AnimeDetailActivity::class.java)
                            .putExtra("subject_id", card.subjectId)
                    )
                }
            },
            onLongClick = { card ->
                if (activeTab == "history") {
                    showHistoryItemActions(card)
                    true
                } else {
                    false
                }
            }
        )
        rv.adapter = adapter

        findViewById<View>(R.id.btn_anime_back).setOnClickListener { finish() }
        findViewById<View>(R.id.btn_anime_do_search).setOnClickListener { runBangumiSearch() }
        findViewById<View>(R.id.btn_anime_direct_search).setOnClickListener { runDirectSourceSearch() }
        etSearch.setOnEditorActionListener { _, actionId, _ ->
            if (actionId == EditorInfo.IME_ACTION_SEARCH) {
                runBangumiSearch()
                true
            } else false
        }

        renderTabs()
        loadCurrentTab()
    }

    override fun onResume() {
        super.onResume()
        if (activeTab == "follows" || activeTab == "history") {
            loadCurrentTab()
        }
    }

    private fun showHistoryItemActions(card: AnimeSubjectCard) {
        val targetId = if (card.kind == "local") card.localItemId else card.subjectId
        if (targetId <= 0) return
        val actions = arrayOf(
            "删除「${card.title}」的观看记录",
            "清空当前账号的全部番剧观看历史"
        )
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("管理观看历史")
            .setItems(actions) { _, which ->
                if (which == 0) {
                    io.execute {
                        runCatching { CinemaApi.deleteAnimeHistoryItem(this, card.kind, targetId) }
                            .onSuccess {
                                main.post {
                                    Toast.makeText(this, "已移除该观看记录", Toast.LENGTH_SHORT).show()
                                    loadCurrentTab()
                                }
                            }
                            .onFailure { e ->
                                main.post { Toast.makeText(this, "删除失败：${e.message}", Toast.LENGTH_SHORT).show() }
                            }
                    }
                } else {
                    AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                        .setTitle("确认清空观看历史？")
                        .setMessage("仅清空当前账号的番剧历史记录，不影响其他账号和本地缓存文件。")
                        .setNegativeButton("取消", null)
                        .setPositiveButton("确认清空") { _, _ ->
                            io.execute {
                                runCatching { CinemaApi.clearAnimeHistory(this) }
                                    .onSuccess {
                                        main.post {
                                            Toast.makeText(this, "已清空番剧观看历史", Toast.LENGTH_SHORT).show()
                                            loadCurrentTab()
                                        }
                                    }
                                    .onFailure { e ->
                                        main.post { Toast.makeText(this, "清空失败：${e.message}", Toast.LENGTH_SHORT).show() }
                                    }
                            }
                        }
                        .show()
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun todayWeekday(): Int {
        val dow = Calendar.getInstance().get(Calendar.DAY_OF_WEEK) // Sun=1, Mon=2..Sat=7
        return if (dow == Calendar.SUNDAY) 7 else dow - 1
    }

    private fun renderTabs() {
        tabsBox.removeAllViews()
        val tabs = listOf(
            "calendar" to "📅 每日放送",
            "follows" to "♥ 我的追番",
            "history" to "🕒 观看历史",
            "heat" to "🔥 热门",
            "rank" to "🏆 高分榜",
            "search" to "🔍 搜番结果"
        )
        val d = resources.displayMetrics.density
        tabs.forEach { (key, label) ->
            val tv = TextView(this).apply {
                text = label
                textSize = 13f
                isFocusable = true
                setPadding((14 * d).toInt(), (7 * d).toInt(), (14 * d).toInt(), (7 * d).toInt())
                val sel = activeTab == key
                setBackgroundResource(if (sel) R.drawable.bg_btn_gold else R.drawable.bg_btn_dark)
                setTextColor(if (sel) Color.parseColor("#090B10") else Color.parseColor("#E5E7EB"))
                val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT)
                lp.marginEnd = (8 * d).toInt()
                layoutParams = lp
                setOnClickListener {
                    activeTab = key
                    renderTabs()
                    loadCurrentTab()
                }
            }
            tabsBox.addView(tv)
        }
        weekdaysScroll.visibility = if (activeTab == "calendar") View.VISIBLE else View.GONE
    }

    private fun renderWeekdays() {
        weekdaysBox.removeAllViews()
        val d = resources.displayMetrics.density
        val today = todayWeekday()
        calendarDays.forEach { day ->
            val tv = TextView(this).apply {
                val suffix = if (day.weekday == today) "·今" else ""
                text = "${day.cn}$suffix (${day.items.size})"
                textSize = 12f
                isFocusable = true
                setPadding((12 * d).toInt(), (6 * d).toInt(), (12 * d).toInt(), (6 * d).toInt())
                val sel = activeWeekday == day.weekday
                setBackgroundResource(if (sel) R.drawable.bg_btn_gold else R.drawable.bg_btn_dark)
                setTextColor(if (sel) Color.parseColor("#090B10") else Color.parseColor("#E5E7EB"))
                val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT)
                lp.marginEnd = (6 * d).toInt()
                layoutParams = lp
                setOnClickListener {
                    activeWeekday = day.weekday
                    renderWeekdays()
                    val list = calendarDays.find { it.weekday == activeWeekday }?.items ?: emptyList()
                    adapter.submit(list)
                    tvStatus.visibility = if (list.isEmpty()) View.VISIBLE else View.GONE
                    if (list.isEmpty()) tvStatus.text = "今日暂无放送条目"
                }
            }
            weekdaysBox.addView(tv)
        }
    }

    private fun loadCurrentTab() {
        swipe.isRefreshing = true
        tvStatus.visibility = View.GONE
        when (activeTab) {
            "calendar" -> io.execute {
                try {
                    val days = CinemaApi.getAnimeCalendar(this)
                    main.post {
                        swipe.isRefreshing = false
                        calendarDays = days
                        renderWeekdays()
                        val list = days.find { it.weekday == activeWeekday }?.items
                            ?: days.firstOrNull()?.items.orEmpty()
                        adapter.submit(list)
                    }
                } catch (e: Exception) {
                    showError("加载每日放送失败：${e.message}")
                }
            }
            "follows" -> io.execute {
                try {
                    val list = CinemaApi.getAnimeFollows(this)
                    main.post {
                        swipe.isRefreshing = false
                        adapter.submit(list)
                        if (list.isEmpty()) {
                            tvStatus.text = "还没有追番，点击任意番剧进入详情页即可追番"
                            tvStatus.visibility = View.VISIBLE
                        }
                    }
                } catch (e: Exception) {
                    showError("加载追番列表失败：${e.message}")
                }
            }
            "history" -> io.execute {
                try {
                    val list = CinemaApi.getAnimeHistory(this)
                    main.post {
                        swipe.isRefreshing = false
                        adapter.submit(list)
                        if (list.isEmpty()) {
                            val name = Prefs.getAuthDisplayName(this).ifBlank { "当前账号" }
                            tvStatus.text = "${name}暂无番剧观看历史（长按历史卡片可删除或清空）"
                            tvStatus.visibility = View.VISIBLE
                        }
                    }
                } catch (e: Exception) {
                    showError("加载观看历史失败：${e.message}")
                }
            }
            "heat", "rank" -> io.execute {
                try {
                    val list = CinemaApi.getAnimeTrending(this, sort = activeTab, page = 1)
                    main.post {
                        swipe.isRefreshing = false
                        adapter.submit(list)
                    }
                } catch (e: Exception) {
                    showError("加载榜单失败：${e.message}")
                }
            }
            "search" -> {
                val q = etSearch.text.toString().trim()
                if (q.isEmpty()) {
                    swipe.isRefreshing = false
                    adapter.submit(emptyList())
                    tvStatus.text = "请在上方输入番剧名称搜索"
                    tvStatus.visibility = View.VISIBLE
                    return
                }
                io.execute {
                    try {
                        val list = CinemaApi.searchAnimeBangumi(this, q, page = 1)
                        main.post {
                            swipe.isRefreshing = false
                            adapter.submit(list)
                            if (list.isEmpty()) {
                                tvStatus.text = "Bangumi 未找到「$q」，可点击右上角「直搜源」直接检索动漫源"
                                tvStatus.visibility = View.VISIBLE
                            }
                        }
                    } catch (e: Exception) {
                        showError("搜索失败：${e.message}")
                    }
                }
            }
        }
    }

    private fun runBangumiSearch() {
        val q = etSearch.text.toString().trim()
        if (q.isEmpty()) {
            Toast.makeText(this, "请输入搜索关键词", Toast.LENGTH_SHORT).show()
            return
        }
        activeTab = "search"
        renderTabs()
        loadCurrentTab()
    }

    private fun runDirectSourceSearch() {
        val q = etSearch.text.toString().trim()
        if (q.isEmpty()) {
            Toast.makeText(this, "请先在搜索框输入关键词再点「直搜源」", Toast.LENGTH_SHORT).show()
            return
        }
        swipe.isRefreshing = true
        Toast.makeText(this, "正在并发直搜全部启用的播放源...", Toast.LENGTH_SHORT).show()
        io.execute {
            try {
                val groups = CinemaApi.searchAnimeDirectSources(this, q)
                val flat = mutableListOf<Triple<String, String, Pair<String, String>>>() // (sourceKey, sourceName, (title, url))
                groups.forEach { g ->
                    val prefix = if (g.isPrivate) "🔒 " else ""
                    g.items.forEach { item ->
                        flat.add(Triple(g.sourceKey, "$prefix${g.sourceName}", item))
                    }
                }
                main.post {
                    swipe.isRefreshing = false
                    if (flat.isEmpty()) {
                        Toast.makeText(this, "各播放源未找到「$q」", Toast.LENGTH_SHORT).show()
                        return@post
                    }
                    val labels = flat.map { "[${it.second}] ${it.third.first}" }.toTypedArray()
                    AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                        .setTitle("直搜结果（共 ${flat.size} 条）")
                        .setItems(labels) { _, idx ->
                            val picked = flat[idx]
                            openDirectSourcePlay(picked.first, picked.second, picked.third.first, picked.third.second)
                        }
                        .setNegativeButton("关闭", null)
                        .show()
                }
            } catch (e: Exception) {
                showError("直搜播放源失败：${e.message}")
            }
        }
    }

    private fun openDirectSourcePlay(sourceKey: String, sourceName: String, title: String, sourceVal: String) {
        swipe.isRefreshing = true
        io.execute {
            try {
                val roads = CinemaApi.getAnimeSourceChapters(this, sourceKey, sourceVal)
                main.post {
                    swipe.isRefreshing = false
                    if (roads.isEmpty()) {
                        Toast.makeText(this, "该条目暂无可用剧集", Toast.LENGTH_SHORT).show()
                        return@post
                    }
                    val syntheticEps = roads.first().episodes.mapIndexed { i, ep ->
                        AnimeEpisodeInfo(
                            epId = 0,
                            sort = (i + 1).toDouble(),
                            epLabel = "${i + 1}",
                            name = ep.name,
                            nameCn = ep.name,
                            airdate = "",
                            positionSec = 0.0,
                            durationSec = 0.0,
                            percent = 0.0,
                            completed = false,
                            cacheReady = false,
                            cacheStatus = "",
                            cacheProgressPct = 0.0
                        )
                    }
                    val probed = listOf(
                        AnimeProbedSource(
                            sourceKey = sourceKey,
                            sourceName = sourceName,
                            matched = true,
                            matchedTitle = title,
                            matchedSource = sourceVal,
                            roads = roads,
                            error = ""
                        )
                    )
                    AnimePlaySession.set(
                        subjectId = 0,
                        subjectTitle = title,
                        coverUrl = "",
                        episodes = syntheticEps,
                        initialIndex = 0,
                        probedSources = probed,
                        sourceKey = sourceKey,
                        roadIdx = 0
                    )
                    startActivity(Intent(this, AnimePlayerActivity::class.java))
                }
            } catch (e: Exception) {
                showError("获取剧集失败：${e.message}")
            }
        }
    }

    private fun showError(msg: String) {
        main.post {
            swipe.isRefreshing = false
            tvStatus.text = msg
            tvStatus.visibility = View.VISIBLE
        }
    }

    private class AnimeGridAdapter(
        private val isTv: Boolean,
        private val onClick: (AnimeSubjectCard) -> Unit,
        private val onLongClick: (AnimeSubjectCard) -> Boolean = { false }
    ) : RecyclerView.Adapter<AnimeGridAdapter.VH>() {

        private var items: List<AnimeSubjectCard> = emptyList()

        fun submit(list: List<AnimeSubjectCard>) {
            items = list
            notifyDataSetChanged()
        }

        class VH(v: View) : RecyclerView.ViewHolder(v) {
            val posterFrame: FrameLayout = v.findViewById(R.id.poster_frame)
            val ivPoster: ImageView = v.findViewById(R.id.iv_poster)
            val tvBadge: TextView = v.findViewById(R.id.tv_badge_tl)
            val pbCard: ProgressBar = v.findViewById(R.id.pb_card)
            val tvTitle: TextView = v.findViewById(R.id.tv_card_title)
            val tvSub: TextView = v.findViewById(R.id.tv_card_sub)
        }

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
            val v = LayoutInflater.from(parent.context).inflate(R.layout.item_media_card, parent, false)
            return VH(v)
        }

        override fun getItemCount(): Int = items.size

        override fun onBindViewHolder(holder: VH, position: Int) {
            val item = items[position]
            val ctx = holder.itemView.context
            val d = ctx.resources.displayMetrics.density
            val lp = holder.posterFrame.layoutParams
            lp.height = ((if (isTv) 210 else 225) * d).toInt()
            holder.posterFrame.layoutParams = lp

            ImageLoader.load(ctx, holder.ivPoster, item.coverUrl, maxWidth = 420)
            holder.tvBadge.text = item.badge.ifBlank { "番剧" }
            holder.tvTitle.text = item.title
            holder.tvSub.text = item.subtitle.ifBlank { "Bangumi" }
            if (item.progressPercent > 0.0) {
                holder.pbCard.visibility = View.VISIBLE
                holder.pbCard.max = 100
                holder.pbCard.progress = item.progressPercent.toInt().coerceIn(1, 100)
            } else {
                holder.pbCard.visibility = View.GONE
            }

            holder.itemView.setOnClickListener { onClick(item) }
            holder.itemView.setOnLongClickListener { onLongClick(item) }
            holder.itemView.setOnFocusChangeListener { v, hasFocus ->
                if (isTv) {
                    val scale = if (hasFocus) 1.05f else 1.0f
                    v.animate().scaleX(scale).scaleY(scale).setDuration(140).start()
                    v.elevation = if (hasFocus) 14f else 0f
                }
            }
        }
    }
}
