package cn.gxd99999.cinema.ui

import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.ProgressBar
import android.widget.TextView
import androidx.recyclerview.widget.RecyclerView
import cn.gxd99999.cinema.R
import cn.gxd99999.cinema.data.ContinueItem
import cn.gxd99999.cinema.data.ImageLoader
import cn.gxd99999.cinema.data.MediaItemSummary

class MediaGridAdapter(
    private val isTv: Boolean,
    private val onClick: (MediaItemSummary) -> Unit
) : RecyclerView.Adapter<MediaGridAdapter.VH>() {

    private var items: List<MediaItemSummary> = emptyList()
    private var wideMode: Boolean = false

    fun submit(list: List<MediaItemSummary>, wide: Boolean = false) {
        items = list
        wideMode = wide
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
        val density = ctx.resources.displayMetrics.density

        // Keep uniform card height per grid mode so mixed movie/anime cards align cleanly
        val isWide = wideMode
        val targetHeightDp = when {
            isTv && isWide -> 130
            isTv -> 210
            isWide -> 180
            else -> 225
        }
        val lp = holder.posterFrame.layoutParams
        lp.height = (targetHeightDp * density).toInt()
        holder.posterFrame.layoutParams = lp

        ImageLoader.load(ctx, holder.ivPoster, item.coverUrl, maxWidth = if (isWide) 560 else 420)

        holder.tvBadge.text = if (item.fileCount > 1) {
            "共 ${item.fileCount} ${if (item.kind == "series") "集" else "段"}"
        } else {
            item.libraryLabel
        }

        holder.tvTitle.text = item.title
        val subParts = mutableListOf<String>()
        item.year?.let { subParts.add(it.toString()) }
        if (item.totalDuration > 0) subParts.add(TimeFmt.formatSec(item.totalDuration))
        if (subParts.isEmpty()) subParts.add(item.libraryLabel)
        holder.tvSub.text = subParts.joinToString(" · ")

        if (item.progressPercent > 0 && !item.progressCompleted) {
            holder.pbCard.visibility = View.VISIBLE
            holder.pbCard.progress = item.progressPercent.toInt().coerceIn(1, 100)
        } else {
            holder.pbCard.visibility = View.GONE
        }

        holder.itemView.setOnClickListener { onClick(item) }
        holder.itemView.setOnFocusChangeListener { v, hasFocus ->
            if (isTv) {
                val scale = if (hasFocus) 1.05f else 1.0f
                v.animate().scaleX(scale).scaleY(scale).setDuration(140).start()
                v.elevation = if (hasFocus) 14f else 0f
            }
        }
    }
}

class ContinueAdapter(
    private val onClick: (ContinueItem) -> Unit
) : RecyclerView.Adapter<ContinueAdapter.VH>() {

    private var items: List<ContinueItem> = emptyList()

    fun submit(list: List<ContinueItem>) {
        items = list
        notifyDataSetChanged()
    }

    class VH(v: View) : RecyclerView.ViewHolder(v) {
        val ivThumb: ImageView = v.findViewById(R.id.iv_cont_thumb)
        val pb: ProgressBar = v.findViewById(R.id.pb_cont)
        val tvTitle: TextView = v.findViewById(R.id.tv_cont_title)
        val tvSub: TextView = v.findViewById(R.id.tv_cont_sub)
    }

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
        val v = LayoutInflater.from(parent.context).inflate(R.layout.item_continue_card, parent, false)
        return VH(v)
    }

    override fun getItemCount(): Int = items.size

    override fun onBindViewHolder(holder: VH, position: Int) {
        val item = items[position]
        ImageLoader.load(holder.itemView.context, holder.ivThumb, item.thumbUrl, maxWidth = 560)
        holder.pb.progress = item.percent.toInt().coerceIn(1, 100)
        holder.tvTitle.text = if (item.fileCount > 1) "${item.title} · ${item.episodeTitle}" else item.title
        holder.tvSub.text = "看到 ${TimeFmt.formatSec(item.positionSec)} / ${TimeFmt.formatSec(item.durationSec)}"
        holder.itemView.setOnClickListener { onClick(item) }
    }
}
