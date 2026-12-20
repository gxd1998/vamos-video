package cn.gxd99999.cinema

import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout
import cn.gxd99999.cinema.data.CinemaApi
import cn.gxd99999.cinema.data.ComicChapterItem
import cn.gxd99999.cinema.data.ImageLoader
import java.util.concurrent.Executors

class ComicChaptersActivity : AppCompatActivity() {

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    private var comicId: Int = 0
    private var comicTitle: String = ""
    private var reversed: Boolean = false
    private var resumeChapterId: Int = 0
    private var chapters: List<ComicChapterItem> = emptyList()

    private lateinit var swipe: SwipeRefreshLayout
    private lateinit var rv: RecyclerView
    private lateinit var tvSummary: TextView
    private lateinit var btnResume: TextView
    private lateinit var btnOrder: TextView
    private lateinit var adapter: ChapterAdapter

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_comic_chapters)

        WindowInsetsControllerCompat(window, window.decorView).apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }
        val root = findViewById<View>(R.id.root_comic_chapters)
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }

        comicId = intent.getIntExtra("comic_id", 0)
        comicTitle = intent.getStringExtra("comic_title") ?: "章节列表"
        if (comicId <= 0) {
            finish()
            return
        }

        swipe = findViewById(R.id.chap_swipe)
        rv = findViewById(R.id.rv_chapters)
        tvSummary = findViewById(R.id.tv_chap_summary)
        btnResume = findViewById(R.id.btn_chap_resume)
        btnOrder = findViewById(R.id.btn_chap_order)

        findViewById<TextView>(R.id.tv_chap_header_title).text = comicTitle
        findViewById<View>(R.id.btn_chap_back).setOnClickListener { finish() }

        swipe.setColorSchemeColors(Color.parseColor("#E5A93C"))
        swipe.setProgressBackgroundColorSchemeColor(Color.parseColor("#181E2C"))
        swipe.setOnRefreshListener { loadChapters() }

        btnOrder.setOnClickListener {
            reversed = !reversed
            btnOrder.text = if (reversed) "↓ 倒序" else "↑ 正序"
            adapter.notifyDataSetChanged()
        }

        btnResume.setOnClickListener {
            val target = chapters.find { it.id == resumeChapterId } ?: chapters.firstOrNull()
            if (target != null) openChapter(target)
        }

        rv.layoutManager = LinearLayoutManager(this)
        adapter = ChapterAdapter { openChapter(it) }
        rv.adapter = adapter
    }

    override fun onResume() {
        super.onResume()
        loadChapters()
    }

    private fun loadChapters() {
        swipe.isRefreshing = true
        io.execute {
            try {
                val resp = CinemaApi.getComicChapters(this, comicId)
                main.post {
                    swipe.isRefreshing = false
                    chapters = resp.chapters
                    resumeChapterId = resp.resumeChapterId
                    tvSummary.text = "共 ${resp.chapterCount} 话 · ${resp.pageCount} 页"
                    val resumeCh = chapters.find { it.id == resumeChapterId } ?: chapters.firstOrNull()
                    if (resumeCh != null) {
                        btnResume.visibility = View.VISIBLE
                        btnResume.text = if (resumeCh.lastReadAt > 0) {
                            "▶ 继续：第 ${resumeCh.chapterIndex + 1} 话"
                        } else {
                            "▶ 从第 1 话开始"
                        }
                    } else {
                        btnResume.visibility = View.GONE
                    }
                    adapter.notifyDataSetChanged()
                }
            } catch (e: Exception) {
                main.post {
                    swipe.isRefreshing = false
                    Toast.makeText(this, "加载章节失败：${e.message}", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    private fun openChapter(ch: ComicChapterItem) {
        val ids = IntArray(chapters.size) { chapters[it].id }
        val titles = Array(chapters.size) { chapters[it].title }
        val pages = IntArray(chapters.size) { chapters[it].pageCount }
        val progress = IntArray(chapters.size) { chapters[it].pageIndex }
        val pos = chapters.indexOfFirst { it.id == ch.id }.coerceAtLeast(0)

        startActivity(
            Intent(this, ComicReaderActivity::class.java)
                .putExtra("comic_id", comicId)
                .putExtra("comic_title", comicTitle)
                .putExtra("chapter_id", ch.id)
                .putExtra("chapter_pos", pos)
                .putExtra("chapter_ids", ids)
                .putExtra("chapter_titles", titles)
                .putExtra("chapter_pages", pages)
                .putExtra("chapter_progress", progress)
                .putExtra("page_count", ch.pageCount)
                .putExtra("page_index", ch.pageIndex)
        )
    }

    inner class ChapVH(v: View) : RecyclerView.ViewHolder(v) {
        val ivCover: ImageView = v.findViewById(R.id.iv_chap_cover)
        val tvTitle: TextView = v.findViewById(R.id.tv_chap_title)
        val tvSub: TextView = v.findViewById(R.id.tv_chap_sub)
        val pb: ProgressBar = v.findViewById(R.id.pb_chap)
    }

    inner class ChapterAdapter(
        private val onClick: (ComicChapterItem) -> Unit
    ) : RecyclerView.Adapter<ChapVH>() {
        private fun itemAt(pos: Int): ComicChapterItem =
            if (reversed) chapters[chapters.size - 1 - pos] else chapters[pos]

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): ChapVH {
            val v = LayoutInflater.from(parent.context).inflate(R.layout.item_comic_chapter, parent, false)
            return ChapVH(v)
        }

        override fun getItemCount(): Int = chapters.size

        override fun onBindViewHolder(holder: ChapVH, position: Int) {
            val ch = itemAt(position)
            ImageLoader.load(this@ComicChaptersActivity, holder.ivCover, ch.coverUrl, maxWidth = 240)
            holder.tvTitle.text = "#${ch.chapterIndex + 1}  ${ch.title}"
            holder.tvTitle.setTextColor(
                if (ch.id == resumeChapterId && ch.lastReadAt > 0) Color.parseColor("#E5A93C")
                else Color.parseColor("#EEF1F7")
            )
            holder.tvSub.text = if (ch.lastReadAt > 0) {
                "读至 ${ch.pageIndex + 1} / ${ch.pageCount} 页（${ch.percent.toInt()}%）"
            } else {
                "${ch.pageCount} 页 · 未读"
            }
            if (ch.percent > 0) {
                holder.pb.visibility = View.VISIBLE
                holder.pb.progress = ch.percent.toInt().coerceIn(1, 100)
            } else {
                holder.pb.visibility = View.GONE
            }
            holder.itemView.setOnClickListener { onClick(ch) }
        }
    }
}
