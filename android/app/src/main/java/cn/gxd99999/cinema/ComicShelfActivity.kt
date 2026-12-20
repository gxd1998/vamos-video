package cn.gxd99999.cinema

import android.app.AlertDialog
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.graphics.Typeface
import android.view.Gravity
import android.widget.EditText
import android.widget.HorizontalScrollView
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
import cn.gxd99999.cinema.data.CinemaApi
import cn.gxd99999.cinema.data.ComicBucket
import cn.gxd99999.cinema.data.ComicBucketsResp
import cn.gxd99999.cinema.data.ComicItem
import cn.gxd99999.cinema.data.ComicPageResp
import cn.gxd99999.cinema.data.ImageLoader
import cn.gxd99999.cinema.data.Prefs
import java.util.concurrent.Executors

class ComicShelfActivity : AppCompatActivity() {

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    private lateinit var swipe: SwipeRefreshLayout
    private lateinit var rv: RecyclerView
    private lateinit var emptyBox: View
    private lateinit var tvEmpty: TextView
    private lateinit var btnUnlockCta: View
    private lateinit var btnSort: TextView
    private lateinit var btnLock: TextView
    private lateinit var btnModeDay: TextView
    private lateinit var btnModeYear: TextView
    private lateinit var btnModeAll: TextView
    private lateinit var scrollPeriods: HorizontalScrollView
    private lateinit var llPeriods: LinearLayout
    private lateinit var llPager: View
    private lateinit var btnPrev: TextView
    private lateinit var btnNext: TextView
    private lateinit var tvPageInfo: TextView

    private var comicSort: String = "rank"
    private var bucketType: String = "day"
    private var bucketKey: String = ""
    private var currentPage: Int = 1
    private var totalPages: Int = 1
    private var totalCount: Int = 0
    private val pageSize: Int = 20
    private var buckets: ComicBucketsResp = ComicBucketsResp(false, emptyList(), emptyList(), 0, 0)
    private var comics: List<ComicItem> = emptyList()
    private lateinit var adapter: ComicGridAdapter

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_comic_shelf)

        WindowInsetsControllerCompat(window, window.decorView).apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }
        val root = findViewById<View>(R.id.root_comic_shelf)
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }

        swipe = findViewById(R.id.comic_swipe)
        rv = findViewById(R.id.rv_comics)
        emptyBox = findViewById(R.id.comic_empty_box)
        tvEmpty = findViewById(R.id.tv_comic_empty)
        btnUnlockCta = findViewById(R.id.btn_comic_unlock_cta)
        btnSort = findViewById(R.id.btn_comic_sort)
        btnLock = findViewById(R.id.btn_comic_lock)
        btnModeDay = findViewById(R.id.btn_mode_day)
        btnModeYear = findViewById(R.id.btn_mode_year)
        btnModeAll = findViewById(R.id.btn_mode_all)
        scrollPeriods = findViewById(R.id.scroll_comic_periods)
        llPeriods = findViewById(R.id.ll_comic_periods)
        llPager = findViewById(R.id.ll_comic_pager)
        btnPrev = findViewById(R.id.btn_comic_prev)
        btnNext = findViewById(R.id.btn_comic_next)
        tvPageInfo = findViewById(R.id.tv_comic_page_info)

        swipe.setColorSchemeColors(Color.parseColor("#E5A93C"))
        swipe.setProgressBackgroundColorSchemeColor(Color.parseColor("#181E2C"))
        swipe.setOnRefreshListener { loadComics() }

        rv.layoutManager = GridLayoutManager(this, 2)
        adapter = ComicGridAdapter { comic ->
            if (comic.isCollection) {
                startActivity(
                    Intent(this, ComicChaptersActivity::class.java)
                        .putExtra("comic_id", comic.id)
                        .putExtra("comic_title", comic.title)
                )
            } else {
                startActivity(
                    Intent(this, ComicReaderActivity::class.java)
                        .putExtra("comic_id", comic.id)
                        .putExtra("comic_title", comic.title)
                        .putExtra("page_count", comic.pageCount)
                        .putExtra("page_index", comic.pageIndex)
                )
            }
        }
        rv.adapter = adapter

        findViewById<View>(R.id.btn_comic_back).setOnClickListener { finish() }
        btnSort.setOnClickListener { onCycleSort() }
        btnLock.setOnClickListener { onToggleLock() }
        btnUnlockCta.setOnClickListener { showPinDialog() }
        btnModeDay.setOnClickListener { selectBucketType("day") }
        btnModeYear.setOnClickListener { selectBucketType("year") }
        btnModeAll.setOnClickListener { selectBucketType("all") }
        btnPrev.setOnClickListener { goPage(currentPage - 1) }
        btnNext.setOnClickListener { goPage(currentPage + 1) }
        tvPageInfo.setOnClickListener { showPageJumpDialog() }
        updateSortLabel()
        updateModeButtons()
    }

    private fun goPage(nextPage: Int) {
        val clamped = nextPage.coerceIn(1, totalPages)
        if (clamped == currentPage) return
        currentPage = clamped
        loadComicsOnly(scrollToTop = true)
    }

    private fun showPageJumpDialog() {
        if (totalPages <= 1) return
        val labels = Array(totalPages) { i -> "第 ${i + 1} 页" }
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("跳转到指定页（共 $totalPages 页 · $totalCount 部）")
            .setSingleChoiceItems(labels, (currentPage - 1).coerceIn(0, totalPages - 1)) { dialog, which ->
                dialog.dismiss()
                goPage(which + 1)
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun selectBucketType(nextType: String) {
        bucketType = nextType
        currentPage = 1
        bucketKey = when (nextType) {
            "day" -> buckets.days.firstOrNull()?.key ?: ""
            "year" -> buckets.years.firstOrNull()?.key ?: ""
            else -> ""
        }
        updateModeButtons()
        renderPeriodPills()
        loadComicsOnly(scrollToTop = true)
    }

    private fun updateModeButtons() {
        fun style(tv: TextView, active: Boolean) {
            tv.setBackgroundResource(if (active) R.drawable.bg_btn_gold else R.drawable.bg_btn_dark)
            tv.setTextColor(if (active) Color.parseColor("#090B10") else Color.parseColor("#EEF1F7"))
            tv.setTypeface(null, if (active) Typeface.BOLD else Typeface.NORMAL)
        }
        btnModeDay.text = if (buckets.days.isNotEmpty()) "📅 日榜 (${buckets.days.size})" else "📅 日榜"
        btnModeYear.text = if (buckets.years.isNotEmpty()) "🏆 年榜 (${buckets.years.size})" else "🏆 年榜"
        btnModeAll.text = if (buckets.totalCount > 0) "全部 (${buckets.totalCount})" else "全部"
        style(btnModeDay, bucketType == "day")
        style(btnModeYear, bucketType == "year")
        style(btnModeAll, bucketType == "all")
    }

    private fun renderPeriodPills() {
        llPeriods.removeAllViews()
        val list: List<ComicBucket> = when (bucketType) {
            "day" -> buckets.days
            "year" -> buckets.years
            else -> emptyList()
        }
        if (list.isEmpty()) {
            scrollPeriods.visibility = View.GONE
            return
        }
        scrollPeriods.visibility = View.VISIBLE
        val dp = resources.displayMetrics.density
        for (b in list) {
            val active = b.key == bucketKey
            val tv = TextView(this).apply {
                text = "${b.label} (${b.count})"
                textSize = 12f
                gravity = Gravity.CENTER
                setPadding((12 * dp).toInt(), (6 * dp).toInt(), (12 * dp).toInt(), (6 * dp).toInt())
                setBackgroundResource(if (active) R.drawable.bg_btn_gold else R.drawable.bg_btn_dark)
                setTextColor(if (active) Color.parseColor("#090B10") else Color.parseColor("#EEF1F7"))
                setTypeface(null, if (active) Typeface.BOLD else Typeface.NORMAL)
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                    (32 * dp).toInt()
                ).apply {
                    marginEnd = (8 * dp).toInt()
                }
                setOnClickListener {
                    bucketKey = b.key
                    currentPage = 1
                    renderPeriodPills()
                    loadComicsOnly(scrollToTop = true)
                }
            }
            llPeriods.addView(tv)
        }
    }

    private fun onCycleSort() {
        comicSort = when (comicSort) {
            "rank" -> "recent"
            "recent" -> "title"
            else -> "rank"
        }
        currentPage = 1
        updateSortLabel()
        loadComicsOnly(scrollToTop = true)
    }

    private fun updateSortLabel() {
        btnSort.text = when (comicSort) {
            "rank" -> "按排行"
            "recent" -> "最近"
            else -> "按名称"
        }
    }

    override fun onResume() {
        super.onResume()
        loadComics()
    }

    private fun loadComics() {
        swipe.isRefreshing = true
        io.execute {
            try {
                val bResp = CinemaApi.getComicBuckets(this)
                if (!bResp.unlocked && Prefs.isPrivateUnlocked()) Prefs.lockPrivate()

                var nextType = bucketType
                var nextKey = bucketKey
                if (nextType == "day") {
                    if (bResp.days.isNotEmpty()) {
                        if (bResp.days.none { it.key == nextKey }) nextKey = bResp.days.first().key
                    } else if (bResp.years.isNotEmpty()) {
                        nextType = "year"
                        nextKey = bResp.years.first().key
                    } else {
                        nextKey = ""
                    }
                } else if (nextType == "year") {
                    if (bResp.years.isNotEmpty()) {
                        if (bResp.years.none { it.key == nextKey }) nextKey = bResp.years.first().key
                    } else if (bResp.days.isNotEmpty()) {
                        nextType = "day"
                        nextKey = bResp.days.first().key
                    } else {
                        nextKey = ""
                    }
                } else {
                    nextKey = ""
                }

                val pageResp = CinemaApi.getComics(
                    this,
                    sort = comicSort,
                    bucketType = nextType,
                    bucketKey = nextKey,
                    page = currentPage,
                    pageSize = pageSize
                )
                if (!pageResp.unlocked && Prefs.isPrivateUnlocked()) Prefs.lockPrivate()
                main.post {
                    swipe.isRefreshing = false
                    buckets = bResp
                    bucketType = nextType
                    bucketKey = nextKey
                    updateModeButtons()
                    renderPeriodPills()
                    applyComicsResult(pageResp, scrollToTop = false)
                }
            } catch (e: Exception) {
                main.post {
                    swipe.isRefreshing = false
                    llPager.visibility = View.GONE
                    emptyBox.visibility = View.VISIBLE
                    tvEmpty.text = "加载漫画列表失败：${e.message}"
                    btnUnlockCta.visibility = View.GONE
                }
            }
        }
    }

    private fun loadComicsOnly(scrollToTop: Boolean = false) {
        swipe.isRefreshing = true
        val reqType = bucketType
        val reqKey = bucketKey
        val reqSort = comicSort
        val reqPage = currentPage
        io.execute {
            try {
                val pageResp = CinemaApi.getComics(
                    this,
                    sort = reqSort,
                    bucketType = reqType,
                    bucketKey = reqKey,
                    page = reqPage,
                    pageSize = pageSize
                )
                if (!pageResp.unlocked && Prefs.isPrivateUnlocked()) Prefs.lockPrivate()
                main.post {
                    swipe.isRefreshing = false
                    applyComicsResult(pageResp, scrollToTop = scrollToTop)
                }
            } catch (e: Exception) {
                main.post {
                    swipe.isRefreshing = false
                    llPager.visibility = View.GONE
                    emptyBox.visibility = View.VISIBLE
                    tvEmpty.text = "加载漫画列表失败：${e.message}"
                    btnUnlockCta.visibility = View.GONE
                }
            }
        }
    }

    private fun applyComicsResult(resp: ComicPageResp, scrollToTop: Boolean) {
        comics = resp.items
        currentPage = resp.page
        totalPages = resp.totalPages
        totalCount = resp.total
        adapter.notifyDataSetChanged()
        if (scrollToTop && comics.isNotEmpty()) {
            rv.scrollToPosition(0)
        }
        btnLock.text = if (Prefs.isPrivateUnlocked()) "🔓 上锁" else "🔒 私密"
        if (totalPages > 1) {
            llPager.visibility = View.VISIBLE
            tvPageInfo.text = "第 $currentPage / $totalPages 页 · 共 $totalCount 部 ▾"
            btnPrev.isEnabled = currentPage > 1
            btnPrev.alpha = if (currentPage > 1) 1.0f else 0.4f
            btnNext.isEnabled = currentPage < totalPages
            btnNext.alpha = if (currentPage < totalPages) 1.0f else 0.4f
        } else {
            llPager.visibility = View.GONE
        }
        if (resp.items.isEmpty()) {
            emptyBox.visibility = View.VISIBLE
            tvEmpty.text = if (!Prefs.isPrivateUnlocked()) {
                "漫画位于私密目录，请先输入 PIN 码解锁查看"
            } else {
                "当前榜单暂无可读取的漫画（支持 ZIP/CBZ 与图片文件夹）"
            }
            btnUnlockCta.visibility = if (!Prefs.isPrivateUnlocked()) View.VISIBLE else View.GONE
        } else {
            emptyBox.visibility = View.GONE
        }
    }

    private fun onToggleLock() {
        if (Prefs.isPrivateUnlocked()) {
            Prefs.lockPrivate()
            Toast.makeText(this, "已重新锁定私密片库", Toast.LENGTH_SHORT).show()
            loadComics()
        } else {
            showPinDialog()
        }
    }

    private fun showPinDialog() {
        val input = EditText(this).apply {
            hint = "请输入私密片库 PIN 码"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            setPadding(40, 28, 40, 28)
        }
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("解锁私密漫画")
            .setView(input)
            .setNegativeButton("取消", null)
            .setPositiveButton("解锁") { _, _ ->
                val pin = input.text.toString().trim()
                if (pin.isNotEmpty()) {
                    io.execute {
                        try {
                            CinemaApi.unlockPrivate(this, pin)
                            main.post {
                                Toast.makeText(this, "已解锁", Toast.LENGTH_SHORT).show()
                                loadComics()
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

    inner class ComicVH(v: View) : RecyclerView.ViewHolder(v) {
        val ivPoster: ImageView = v.findViewById(R.id.iv_poster)
        val tvBadge: TextView = v.findViewById(R.id.tv_badge_tl)
        val pbCard: ProgressBar = v.findViewById(R.id.pb_card)
        val tvTitle: TextView = v.findViewById(R.id.tv_card_title)
        val tvSub: TextView = v.findViewById(R.id.tv_card_sub)
    }

    inner class ComicGridAdapter(
        private val onClick: (ComicItem) -> Unit
    ) : RecyclerView.Adapter<ComicVH>() {
        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): ComicVH {
            val v = LayoutInflater.from(parent.context).inflate(R.layout.item_media_card, parent, false)
            return ComicVH(v)
        }

        override fun getItemCount(): Int = comics.size

        override fun onBindViewHolder(holder: ComicVH, position: Int) {
            val item = comics[position]
            ImageLoader.load(this@ComicShelfActivity, holder.ivPoster, item.coverUrl, maxWidth = 480)
            val unitLabel = if (item.isCollection) "共 ${item.chapterCount} 话" else "${item.pageCount} 页"
            if (item.rankOrder != null) {
                holder.tvBadge.text = "#${item.rankOrder} · $unitLabel"
                holder.tvBadge.setTextColor(Color.parseColor("#E5A93C"))
            } else {
                holder.tvBadge.text = unitLabel
                holder.tvBadge.setTextColor(Color.WHITE)
            }
            holder.tvTitle.text = item.title
            holder.tvSub.text = if (item.isCollection) {
                if (item.lastReadAt > 0 && item.lastChapterIndex >= 0) {
                    "读至第 ${item.lastChapterIndex + 1} 话 · 第 ${item.pageIndex + 1} 页"
                } else {
                    "共 ${item.chapterCount} 话 · ${item.pageCount} 页"
                }
            } else if (item.lastReadAt > 0) {
                "读至 ${item.pageIndex + 1} / ${item.pageCount} 页"
            } else {
                "未读 · ${item.pageCount} 页"
            }
            if (item.percent > 0) {
                holder.pbCard.visibility = View.VISIBLE
                holder.pbCard.progress = item.percent.toInt().coerceIn(1, 100)
            } else {
                holder.pbCard.visibility = View.GONE
            }
            holder.itemView.setOnClickListener { onClick(item) }
        }
    }
}
