package cn.gxd99999.cinema.data

data class LibraryInfo(
    val key: String,
    val label: String,
    val kind: String,
    val isPrivate: Boolean,
    val itemCount: Int
)

data class ContinueItem(
    val itemId: Int,
    val fileId: Int,
    val title: String,
    val episodeTitle: String,
    val fileCount: Int,
    val libraryKey: String,
    val positionSec: Double,
    val durationSec: Double,
    val percent: Double,
    val width: Int,
    val height: Int,
    val thumbUrl: String
)

data class MediaItemSummary(
    val id: Int,
    val libraryKey: String,
    val libraryLabel: String,
    val kind: String,
    val isPrivate: Boolean,
    val title: String,
    val year: Int?,
    val overview: String,
    val rating: Double?,
    val coverAspect: String,
    val coverUrl: String,
    val backdropUrl: String,
    val fileCount: Int,
    val totalDuration: Double,
    val progressPercent: Double,
    val progressCompleted: Boolean
)

data class SubtitleTrackInfo(
    val key: String,
    val source: String,
    val isText: Boolean,
    val language: String,
    val label: String,
    val vttUrl: String,
    val rawUrl: String
)

data class AudioTrackInfo(
    val index: Int,
    val order: Int,
    val codec: String,
    val channels: Int,
    val language: String,
    val label: String
)

data class MediaFileInfo(
    val id: Int,
    val itemId: Int,
    val fileName: String,
    val episodeTitle: String,
    val seasonNum: Int,
    val episodeNum: Int,
    val fileSize: Long,
    val duration: Double,
    val width: Int,
    val height: Int,
    val videoCodec: String,
    val audioCodec: String,
    val streamUrl: String,
    val thumbUrl: String,
    val positionSec: Double,
    val percent: Double,
    val completed: Boolean,
    val audioTracks: List<AudioTrackInfo>,
    val subtitles: List<SubtitleTrackInfo>
)

data class MediaItemDetail(
    val summary: MediaItemSummary,
    val resumeFileId: Int,
    val files: List<MediaFileInfo>
)

data class FeedEntry(
    val itemId: Int,
    val fileId: Int,
    val title: String,
    val episodeTitle: String,
    val fileCount: Int,
    val libraryKey: String,
    val libraryLabel: String,
    val isPrivate: Boolean,
    val duration: Double,
    val width: Int,
    val height: Int,
    val videoCodec: String,
    val streamUrl: String,
    val thumbUrl: String,
    val audioTracks: List<AudioTrackInfo>,
    val subtitles: List<SubtitleTrackInfo>
)

data class ComicBucket(
    val key: String,
    val label: String,
    val count: Int
)

data class ComicBucketsResp(
    val unlocked: Boolean,
    val days: List<ComicBucket>,
    val years: List<ComicBucket>,
    val otherCount: Int,
    val totalCount: Int
)

data class ComicPageResp(
    val unlocked: Boolean,
    val page: Int,
    val pageSize: Int,
    val total: Int,
    val totalPages: Int,
    val items: List<ComicItem>
)

data class ComicChapterItem(
    val id: Int,
    val chapterIndex: Int,
    val title: String,
    val sourceType: String,
    val pageCount: Int,
    val fileSize: Long,
    val pageIndex: Int,
    val percent: Double,
    val lastReadAt: Long,
    val coverUrl: String
)

data class ComicChaptersResp(
    val id: Int,
    val title: String,
    val chapterCount: Int,
    val pageCount: Int,
    val coverUrl: String,
    val resumeChapterId: Int,
    val chapters: List<ComicChapterItem>
)

data class ComicItem(
    val id: Int,
    val title: String,
    val rankOrder: Int?,
    val sourceType: String,
    val isPrivate: Boolean,
    val isCollection: Boolean,
    val chapterCount: Int,
    val pageCount: Int,
    val fileSize: Long,
    val pageIndex: Int,
    val percent: Double,
    val lastReadAt: Long,
    val lastChapterIndex: Int,
    val coverUrl: String
)

data class LiveChannel(
    val id: Int,
    val tvgId: String,
    val name: String,
    val group: String,
    val logo: String,
    val sources: List<String>
)
