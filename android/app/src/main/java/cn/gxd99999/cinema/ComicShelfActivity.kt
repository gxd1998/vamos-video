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
import android.widget.EditText
import android.widget.ImageView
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
import cn.gxd99999.cinema.data.ComicItem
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

    private var comicSort: String = "rank"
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

        swipe.setColorSchemeColors(Color.parseColor("#E5A93C"))
        swipe.setProgressBackgroundColorSchemeColor(Color.parseColor("#181E2C"))
        swipe.setOnRefreshListener { loadComics() }

        rv.layoutManager = GridLayoutManager(this, 2)
        adapter = ComicGridAdapter { comic ->
            startActivity(
                Intent(this, ComicReaderActivity::class.java)
                    .putExtra("comic_id", comic.id)
                    .putExtra("comic_title", comic.title)
                    .putExtra("page_count", comic.pageCount)
                    .putExtra("page_index", comic.pageIndex)
            )
        }
        rv.adapter = adapter

        findViewById<View>(R.id.btn_comic_back).setOnClickListener { finish() }
        btnSort.setOnClickListener { onCycleSort() }
        btnLock.setOnClickListener { onToggleLock() }
        btnUnlockCta.setOnClickListener { showPinDialog() }
        updateSortLabel()
    }

    private fun onCycleSort() {
        comicSort = when (comicSort) {
            "rank" -> "recent"
            "recent" -> "title"
            else -> "rank"
        }
        updateSortLabel()
        loadComics()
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
                val (unlocked, items) = CinemaApi.getComics(this, sort = comicSort)
                if (!unlocked && Prefs.isPrivateUnlocked()) Prefs.lockPrivate()
                main.post {
                    swipe.isRefreshing = false
                    comics = items
                    adapter.notifyDataSetChanged()
                    btnLock.text = if (Prefs.isPrivateUnlocked()) "🔓 上锁" else "🔒 私密"
                    if (items.isEmpty()) {
                        emptyBox.visibility = View.VISIBLE
                        tvEmpty.text = if (!Prefs.isPrivateUnlocked()) {
                            "漫画位于私密目录，请先输入 PIN 码解锁查看"
                        } else {
                            "目录中暂无可读取的漫画（支持 ZIP/CBZ 与图片文件夹）"
                        }
                        btnUnlockCta.visibility = if (!Prefs.isPrivateUnlocked()) View.VISIBLE else View.GONE
                    } else {
                        emptyBox.visibility = View.GONE
                    }
                }
            } catch (e: Exception) {
                main.post {
                    swipe.isRefreshing = false
                    emptyBox.visibility = View.VISIBLE
                    tvEmpty.text = "加载漫画列表失败：${e.message}"
                    btnUnlockCta.visibility = View.GONE
                }
            }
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
            if (item.rankOrder != null) {
                holder.tvBadge.text = "#${item.rankOrder} · ${item.pageCount} 页"
                holder.tvBadge.setTextColor(Color.parseColor("#E5A93C"))
            } else {
                holder.tvBadge.text = "${item.pageCount} 页"
                holder.tvBadge.setTextColor(Color.WHITE)
            }
            holder.tvTitle.text = item.title
            holder.tvSub.text = if (item.lastReadAt > 0) {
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
