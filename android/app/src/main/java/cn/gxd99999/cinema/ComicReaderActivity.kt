package cn.gxd99999.cinema

import android.graphics.Color
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.GestureDetector
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.SeekBar
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import androidx.viewpager2.widget.ViewPager2
import cn.gxd99999.cinema.data.CinemaApi
import cn.gxd99999.cinema.data.ImageLoader
import cn.gxd99999.cinema.data.Prefs
import java.util.concurrent.Executors

class ComicReaderActivity : AppCompatActivity() {

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    private var comicId: Int = 0
    private var comicTitle: String = ""
    private var chapterId: Int = 0
    private var chapterPos: Int = -1
    private var chapterIds: IntArray = IntArray(0)
    private var chapterTitles: Array<String> = emptyArray()
    private var chapterPages: IntArray = IntArray(0)
    private var chapterProgress: IntArray = IntArray(0)
    private var pageCount: Int = 0
    private var currentPage: Int = 0

    private var readMode: String = "scroll" // scroll | paged
    private var compressWidth: Int = 0
    private var hudVisible: Boolean = true
    private var seeking: Boolean = false

    private lateinit var rvScroll: RecyclerView
    private lateinit var vpPaged: ViewPager2
    private lateinit var hudTop: View
    private lateinit var hudBottom: View
    private lateinit var llChapterNav: View
    private lateinit var btnPrevCh: TextView
    private lateinit var btnNextCh: TextView
    private lateinit var tvReaderTitle: TextView
    private lateinit var tvCornerPage: TextView
    private lateinit var tvPageNum: TextView
    private lateinit var sbPage: SeekBar
    private lateinit var btnMode: TextView
    private lateinit var btnQuality: TextView

    private lateinit var scrollAdapter: ScrollPageAdapter
    private lateinit var pagedAdapter: PagedPageAdapter

    private val saveRunnable = Runnable {
        persistCurrentProgress()
    }

    private fun persistCurrentProgress() {
        val cid = comicId
        val chId = chapterId
        val p = currentPage
        if (chapterPos in chapterProgress.indices) {
            chapterProgress[chapterPos] = p
        }
        io.execute {
            runCatching {
                if (chId > 0) CinemaApi.saveComicChapterProgress(this, cid, chId, p)
                else CinemaApi.saveComicProgress(this, cid, p)
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_comic_reader)

        WindowInsetsControllerCompat(window, window.decorView).apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }

        comicId = intent.getIntExtra("comic_id", 0)
        comicTitle = intent.getStringExtra("comic_title") ?: "漫画阅读"
        chapterId = intent.getIntExtra("chapter_id", 0)
        chapterPos = intent.getIntExtra("chapter_pos", -1)
        chapterIds = intent.getIntArrayExtra("chapter_ids") ?: IntArray(0)
        chapterTitles = intent.getStringArrayExtra("chapter_titles") ?: emptyArray()
        chapterPages = intent.getIntArrayExtra("chapter_pages") ?: IntArray(0)
        chapterProgress = intent.getIntArrayExtra("chapter_progress") ?: IntArray(0)
        pageCount = intent.getIntExtra("page_count", 0)
        currentPage = intent.getIntExtra("page_index", 0).coerceIn(0, (pageCount - 1).coerceAtLeast(0))
        if (comicId <= 0 || pageCount <= 0) {
            finish()
            return
        }

        readMode = Prefs.getComicMode(this)
        // Auto use fast WebP downscale on WAN, full original on LAN
        compressWidth = if (Prefs.getNetMode(this) == "lan") 0 else 1080

        rvScroll = findViewById(R.id.rv_comic_scroll)
        vpPaged = findViewById(R.id.vp_comic_paged)
        hudTop = findViewById(R.id.comic_hud_top)
        hudBottom = findViewById(R.id.comic_hud_bottom)
        llChapterNav = findViewById(R.id.ll_reader_chapter_nav)
        btnPrevCh = findViewById(R.id.btn_reader_prev_ch)
        btnNextCh = findViewById(R.id.btn_reader_next_ch)
        tvReaderTitle = findViewById(R.id.tv_reader_title)
        tvCornerPage = findViewById(R.id.tv_comic_corner_page)
        tvPageNum = findViewById(R.id.tv_comic_page_num)
        sbPage = findViewById(R.id.sb_comic_page)
        btnMode = findViewById(R.id.btn_reader_mode)
        btnQuality = findViewById(R.id.btn_reader_quality)

        val d = resources.displayMetrics.density
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.root_comic_reader)) { _, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            hudTop.setPadding(
                (12 * d).toInt() + bars.left,
                (10 * d).toInt() + bars.top,
                (12 * d).toInt() + bars.right,
                (10 * d).toInt()
            )
            hudBottom.setPadding(
                (14 * d).toInt() + bars.left,
                (12 * d).toInt(),
                (14 * d).toInt() + bars.right,
                (12 * d).toInt() + bars.bottom
            )
            val lp = tvCornerPage.layoutParams as FrameLayout.LayoutParams
            lp.bottomMargin = (12 * d).toInt() + bars.bottom
            tvCornerPage.layoutParams = lp
            insets
        }

        findViewById<View>(R.id.btn_reader_back).setOnClickListener { finish() }
        findViewById<View>(R.id.btn_comic_prev).setOnClickListener { jumpToPage(currentPage - 1) }
        findViewById<View>(R.id.btn_comic_next).setOnClickListener { jumpToPage(currentPage + 1) }
        btnPrevCh.setOnClickListener { switchChapter(chapterPos - 1) }
        btnNextCh.setOnClickListener { switchChapter(chapterPos + 1) }
        updateChapterNavUi()

        btnMode.setOnClickListener {
            readMode = if (readMode == "scroll") "paged" else "scroll"
            Prefs.setComicMode(this, readMode)
            applyModeUi()
        }
        btnQuality.setOnClickListener {
            compressWidth = if (compressWidth > 0) 0 else 1080
            updateQualityBtn()
            scrollAdapter.notifyDataSetChanged()
            pagedAdapter.notifyDataSetChanged()
        }

        sbPage.max = (pageCount - 1).coerceAtLeast(0)
        sbPage.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                if (fromUser) {
                    tvPageNum.text = "${progress + 1} / $pageCount"
                    tvCornerPage.text = "${progress + 1} / $pageCount"
                }
            }

            override fun onStartTrackingTouch(sb: SeekBar?) {
                seeking = true
            }

            override fun onStopTrackingTouch(sb: SeekBar?) {
                seeking = false
                jumpToPage(sb?.progress ?: 0)
            }
        })

        setupScrollReader()
        setupPagedReader()
        updateQualityBtn()
        applyModeUi()
        updatePageIndicator()
    }

    private fun updateChapterNavUi() {
        if (chapterId > 0 && chapterPos in chapterTitles.indices) {
            tvReaderTitle.text = "第 ${chapterPos + 1} 话 · ${chapterTitles[chapterPos]}"
            llChapterNav.visibility = View.VISIBLE
            val hasPrev = chapterPos > 0
            val hasNext = chapterPos + 1 < chapterIds.size
            btnPrevCh.isEnabled = hasPrev
            btnPrevCh.alpha = if (hasPrev) 1.0f else 0.38f
            btnNextCh.isEnabled = hasNext
            btnNextCh.alpha = if (hasNext) 1.0f else 0.38f
        } else {
            tvReaderTitle.text = comicTitle
            llChapterNav.visibility = View.GONE
        }
    }

    private fun switchChapter(newPos: Int) {
        if (newPos !in chapterIds.indices || newPos == chapterPos) return
        main.removeCallbacks(saveRunnable)
        persistCurrentProgress()
        chapterPos = newPos
        chapterId = chapterIds[newPos]
        pageCount = chapterPages.getOrElse(newPos) { 1 }.coerceAtLeast(1)
        currentPage = chapterProgress.getOrElse(newPos) { 0 }.coerceIn(0, pageCount - 1)
        sbPage.max = (pageCount - 1).coerceAtLeast(0)
        updateChapterNavUi()
        scrollAdapter.notifyDataSetChanged()
        pagedAdapter.notifyDataSetChanged()
        applyModeUi()
        updatePageIndicator()
    }

    private fun pageRelUrl(index: Int): String {
        val basePath = if (chapterId > 0) {
            "/api/comics/$comicId/chapters/$chapterId/page/$index"
        } else {
            "/api/comics/$comicId/page/$index"
        }
        return if (compressWidth > 0) "$basePath?w=$compressWidth" else basePath
    }

    private fun setupScrollReader() {
        val lm = LinearLayoutManager(this, LinearLayoutManager.VERTICAL, false)
        rvScroll.layoutManager = lm
        scrollAdapter = ScrollPageAdapter()
        rvScroll.adapter = scrollAdapter
        rvScroll.addOnScrollListener(object : RecyclerView.OnScrollListener() {
            override fun onScrolled(recyclerView: RecyclerView, dx: Int, dy: Int) {
                if (readMode != "scroll" || seeking) return
                val first = lm.findFirstVisibleItemPosition()
                if (first != RecyclerView.NO_POSITION && first != currentPage) {
                    currentPage = first
                    updatePageIndicator()
                    scheduleProgressSave()
                }
            }
        })
    }

    private fun setupPagedReader() {
        pagedAdapter = PagedPageAdapter()
        vpPaged.adapter = pagedAdapter
        vpPaged.offscreenPageLimit = 2
        vpPaged.registerOnPageChangeCallback(object : ViewPager2.OnPageChangeCallback() {
            override fun onPageSelected(position: Int) {
                if (readMode != "paged") return
                if (position != currentPage) {
                    currentPage = position
                    updatePageIndicator()
                    scheduleProgressSave()
                }
            }
        })
    }

    private fun applyModeUi() {
        if (readMode == "scroll") {
            btnMode.text = "条漫"
            vpPaged.visibility = View.GONE
            rvScroll.visibility = View.VISIBLE
            rvScroll.scrollToPosition(currentPage)
        } else {
            btnMode.text = "翻页"
            rvScroll.visibility = View.GONE
            vpPaged.visibility = View.VISIBLE
            vpPaged.setCurrentItem(currentPage, false)
        }
    }

    private fun updateQualityBtn() {
        btnQuality.text = if (compressWidth > 0) "省流" else "原图"
        btnQuality.setTextColor(
            if (compressWidth > 0) Color.parseColor("#7DD3FC") else Color.parseColor("#E5A93C")
        )
    }

    private fun jumpToPage(idx: Int) {
        val target = idx.coerceIn(0, (pageCount - 1).coerceAtLeast(0))
        currentPage = target
        updatePageIndicator()
        scheduleProgressSave()
        if (readMode == "scroll") {
            (rvScroll.layoutManager as? LinearLayoutManager)?.scrollToPositionWithOffset(target, 0)
        } else {
            vpPaged.setCurrentItem(target, false)
        }
    }

    private fun updatePageIndicator() {
        val label = "${currentPage + 1} / $pageCount"
        tvPageNum.text = label
        tvCornerPage.text = label
        if (!seeking) sbPage.progress = currentPage
    }

    private fun toggleHud() {
        hudVisible = !hudVisible
        val vis = if (hudVisible) View.VISIBLE else View.GONE
        hudTop.visibility = vis
        hudBottom.visibility = vis
    }

    private fun scheduleProgressSave() {
        main.removeCallbacks(saveRunnable)
        main.postDelayed(saveRunnable, 700)
    }

    override fun onPause() {
        super.onPause()
        main.removeCallbacks(saveRunnable)
        persistCurrentProgress()
    }

    inner class ImgVH(val iv: ImageView) : RecyclerView.ViewHolder(iv)

    inner class ScrollPageAdapter : RecyclerView.Adapter<ImgVH>() {
        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): ImgVH {
            val d = parent.resources.displayMetrics.density
            val iv = ImageView(parent.context).apply {
                layoutParams = RecyclerView.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT
                )
                adjustViewBounds = true
                scaleType = ImageView.ScaleType.FIT_CENTER
                minimumHeight = (300 * d).toInt()
                setBackgroundColor(Color.parseColor("#0A0C10"))
                setOnClickListener { toggleHud() }
            }
            return ImgVH(iv)
        }

        override fun getItemCount(): Int = pageCount

        override fun onBindViewHolder(holder: ImgVH, position: Int) {
            ImageLoader.load(this@ComicReaderActivity, holder.iv, pageRelUrl(position), maxWidth = 1440)
        }
    }

    inner class PagedPageAdapter : RecyclerView.Adapter<ImgVH>() {
        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): ImgVH {
            val iv = ImageView(parent.context).apply {
                layoutParams = ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.MATCH_PARENT
                )
                scaleType = ImageView.ScaleType.FIT_CENTER
                setBackgroundColor(Color.parseColor("#050608"))
            }
            val detector = GestureDetector(parent.context, object : GestureDetector.SimpleOnGestureListener() {
                override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
                    val w = iv.width.coerceAtLeast(1)
                    when {
                        e.x < w * 0.30f -> jumpToPage(currentPage - 1)
                        e.x > w * 0.70f -> jumpToPage(currentPage + 1)
                        else -> toggleHud()
                    }
                    return true
                }
            })
            iv.setOnTouchListener { _, ev ->
                detector.onTouchEvent(ev)
                true
            }
            return ImgVH(iv)
        }

        override fun getItemCount(): Int = pageCount

        override fun onBindViewHolder(holder: ImgVH, position: Int) {
            ImageLoader.load(this@ComicReaderActivity, holder.iv, pageRelUrl(position), maxWidth = 1600)
        }
    }
}
