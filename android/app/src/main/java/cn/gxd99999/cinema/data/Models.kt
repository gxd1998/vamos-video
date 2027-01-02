package cn.gxd99999.cinema.data

data class AuthUser(
    val id: Int,
    val username: String,
    val displayName: String,
    val role: String,
    val isAdmin: Boolean,
    val canAccessPrivate: Boolean
)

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

// ---------- Online Anime (AnimeFlow Hub) Models ----------

data class AnimeSubjectCard(
    val subjectId: Int,
    val title: String,
    val titleCn: String,
    val originalTitle: String,
    val coverUrl: String,
    val score: Double?,
    val rank: Int?,
    val airDate: String,
    val totalEpisodes: Int,
    val followed: Boolean = false,
    val subtitle: String = "",
    val badge: String = "",
    val kind: String = "online",
    val localItemId: Int = 0,
    val progressPercent: Double = 0.0,
    val isPrivate: Boolean = false
)

data class AnimeCalendarDay(
    val weekday: Int,
    val cn: String,
    val items: List<AnimeSubjectCard>
)

data class AnimeEpisodeInfo(
    val epId: Int,
    val sort: Double,
    val epLabel: String,
    val name: String,
    val nameCn: String,
    val airdate: String,
    val positionSec: Double,
    val durationSec: Double,
    val percent: Double,
    val completed: Boolean,
    val cacheReady: Boolean,
    val cacheStatus: String,
    val cacheProgressPct: Double
)

data class AnimeSubjectDetail(
    val subjectId: Int,
    val title: String,
    val titleCn: String,
    val originalTitle: String,
    val coverUrl: String,
    val score: Double?,
    val rank: Int?,
    val airDate: String,
    val totalEpisodes: Int,
    val summary: String,
    val tags: List<String>,
    val episodes: List<AnimeEpisodeInfo>,
    val resumeEpSort: Double,
    val followed: Boolean,
    val autoCache: Boolean,
    val preferredSourceKey: String
)

data class AnimeSourceEp(
    val name: String,
    val url: String
)

data class AnimeSourceRoad(
    val name: String,
    val episodes: List<AnimeSourceEp>
)

data class AnimeProbedSource(
    val sourceKey: String,
    val sourceName: String,
    val matched: Boolean,
    val matchedTitle: String,
    val matchedSource: String,
    val roads: List<AnimeSourceRoad>,
    val error: String,
    val priority: Int = 100
)

data class AnimeDirectSearchGroup(
    val sourceKey: String,
    val sourceName: String,
    val isPrivate: Boolean,
    val items: List<Pair<String, String>>,
    val error: String
)

data class AnimeResolvedStream(
    val mode: String, // local_cache | direct | proxy
    val isHls: Boolean,
    val directUrl: String,
    val proxyUrl: String,
    val preferProxy: Boolean,
    val sourceKey: String
)

data class AnimeEpisodeCacheStatus(
    val cached: Boolean,
    val status: String,
    val progressPct: Double,
    val fileSize: Long,
    val taskId: Int,
    val streamUrl: String = "",
    val autoCacheOnWatch: Boolean
)
