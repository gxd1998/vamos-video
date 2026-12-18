<template>
  <div class="modal-mask" @click.self="$emit('close')">
    <div class="modal-panel detail-panel">
      <!-- Backdrop Header -->
      <div class="detail-hero" :style="heroStyle">
        <div class="detail-hero-scrim"></div>
        <button class="close-btn" @click="$emit('close')">✕</button>
        <div class="detail-hero-content">
          <div class="detail-poster" :class="{ wide: item.cover_aspect === 'wide' }">
            <img v-if="item.cover_url" :src="withPt(item.cover_url)" :alt="item.title" />
            <div v-else class="poster-placeholder">{{ item.title }}</div>
          </div>
          <div class="detail-info">
            <div class="detail-badges">
              <span class="tag accent">{{ item.library_label }}</span>
              <span v-if="item.year" class="tag">{{ item.year }}</span>
              <span v-if="item.rating" class="tag">★ {{ item.rating }}</span>
              <span v-if="primaryRes" class="tag">{{ primaryRes }}</span>
              <span v-if="primaryFile?.video_codec" class="tag">{{ primaryFile.video_codec.toUpperCase() }}</span>
              <span v-if="primaryFile?.audio_tracks?.length > 1" class="tag">{{ primaryFile.audio_tracks.length }} 音轨</span>
            </div>
            <h2 class="detail-title">{{ item.title }}</h2>
            <p class="detail-overview">
              {{ item.overview || '暂无简介，可点击下方「编辑 / 补海报」手动填写或一键从 TMDB 刮削中文海报与简介。' }}
            </p>
            <div class="detail-actions">
              <button class="btn btn-primary big-play" @click="$emit('play', item, item.resume_file_id)">
                ▶ {{ resumeText }}
              </button>
              <button class="btn" @click="editOpen = !editOpen">
                ✎ {{ editOpen ? '收起编辑' : '编辑 / 补海报' }}
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- Optional Metadata Edit & TMDB Scrape Drawer -->
      <div v-if="editOpen" class="edit-box">
        <div class="edit-tabs">
          <button class="btn" :class="{ 'btn-primary': editTab === 'manual' }" @click="editTab = 'manual'">手动编辑 & 换封面</button>
          <button class="btn" :class="{ 'btn-primary': editTab === 'tmdb' }" @click="editTab = 'tmdb'">一键 TMDB 中文刮削</button>
        </div>

        <div v-if="editTab === 'manual'" class="manual-form">
          <div class="form-row">
            <div class="field" style="flex:2">
              <label>影片标题</label>
              <input class="input" v-model="metaForm.title" />
            </div>
            <div class="field" style="flex:1">
              <label>年份</label>
              <input class="input" type="number" v-model.number="metaForm.year" placeholder="2026" />
            </div>
            <div class="field" style="flex:1">
              <label>评分</label>
              <input class="input" type="number" step="0.1" v-model.number="metaForm.rating" placeholder="8.5" />
            </div>
          </div>
          <div class="field">
            <label>简介</label>
            <textarea class="input" rows="3" v-model="metaForm.overview" placeholder="输入剧情简介..."></textarea>
          </div>
          <div class="form-actions">
            <label class="btn" style="cursor:pointer">
              🖼 上传本地封面图
              <input type="file" accept="image/*" style="display:none" @change="onCoverUpload" />
            </label>
            <button class="btn btn-primary" :disabled="savingMeta" @click="saveMeta">
              {{ savingMeta ? '保存中...' : '保存修改' }}
            </button>
          </div>
        </div>

        <div v-else class="tmdb-box">
          <div class="form-row">
            <input class="input" v-model="tmdbQuery" placeholder="输入中文或英文片名..." @keyup.enter="runTmdbSearch" />
            <button class="btn btn-primary" :disabled="tmdbLoading" @click="runTmdbSearch">
              {{ tmdbLoading ? '搜索中...' : '搜索 TMDB' }}
            </button>
          </div>
          <p v-if="tmdbError" style="color:#f5b4b4;font-size:12px;margin-top:8px">{{ tmdbError }}</p>
          <div v-if="tmdbResults.length" class="tmdb-list">
            <div v-for="r in tmdbResults" :key="r.tmdb_id" class="tmdb-item">
              <img v-if="r.poster_url" :src="r.poster_url" class="tmdb-poster" />
              <div class="tmdb-meta">
                <div class="tmdb-title">{{ r.title }} <span v-if="r.year">({{ r.year }})</span></div>
                <div class="tmdb-ov">{{ r.overview || '暂无中文简介' }}</div>
              </div>
              <button class="btn btn-primary" :disabled="applyingTmdb" @click="applyTmdb(r)">应用</button>
            </div>
          </div>
        </div>
      </div>

      <!-- Episodes / Files List -->
      <div class="episodes-section">
        <div class="section-header" style="margin-bottom:12px">
          <h2>{{ item.files.length > 1 ? `选集 / 分段（共 ${item.files.length} 个）` : '视频文件信息' }}</h2>
          <span class="section-sub">{{ formatBytes(primaryFile?.file_size) }}</span>
        </div>
        <div class="episode-grid">
          <div
            v-for="f in item.files"
            :key="f.id"
            class="ep-card"
            :class="{ active: f.id === item.resume_file_id }"
            @click="$emit('play', item, f.id)"
          >
            <div class="ep-thumb">
              <img v-if="f.thumb_url" :src="withPt(f.thumb_url)" loading="lazy" />
              <div v-else class="ep-thumb-ph">▶</div>
              <div v-if="f.progress.percent > 0" class="progress-bar">
                <div class="progress-bar-fill" :style="{ width: f.progress.percent + '%' }"></div>
              </div>
            </div>
            <div class="ep-body">
              <div class="ep-title">{{ f.episode_title }}</div>
              <div class="ep-sub">
                {{ formatTime(f.duration) }}
                <span v-if="f.subtitles?.length"> · {{ f.subtitles.length }} 字幕</span>
                <span v-if="f.progress.percent > 0"> · 已看 {{ Math.round(f.progress.percent) }}%</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { apiFetch, withPt } from '../api'
import { formatBytes, formatResolution, formatTime } from '../utils'

const props = defineProps({
  item: { type: Object, required: true },
})
const emit = defineEmits(['close', 'play', 'updated', 'toast'])

const editOpen = ref(false)
const editTab = ref('manual')
const savingMeta = ref(false)

const metaForm = reactive({
  title: props.item.title || '',
  year: props.item.year || null,
  rating: props.item.rating || null,
  overview: props.item.overview || '',
})

const tmdbQuery = ref(props.item.title || '')
const tmdbLoading = ref(false)
const applyingTmdb = ref(false)
const tmdbError = ref('')
const tmdbResults = ref([])

const primaryFile = computed(() => props.item.files?.[0] || null)
const primaryRes = computed(() =>
  primaryFile.value ? formatResolution(primaryFile.value.width, primaryFile.value.height) : ''
)

const resumeFile = computed(
  () => props.item.files.find((f) => f.id === props.item.resume_file_id) || primaryFile.value
)

const resumeText = computed(() => {
  const f = resumeFile.value
  if (!f) return '立即播放'
  if (f.progress?.position_sec > 5 && !f.progress?.completed) {
    const prefix = props.item.files.length > 1 ? `续播 ${f.episode_title} · ` : '继续播放 · '
    return prefix + formatTime(f.progress.position_sec)
  }
  return props.item.files.length > 1 ? `播放 ${f.episode_title}` : '立即播放'
})

const heroStyle = computed(() => {
  const bg = props.item.backdrop_url || props.item.cover_url
  if (!bg) return {}
  return {
    backgroundImage: `url("${withPt(bg)}")`,
    backgroundSize: 'cover',
    backgroundPosition: 'center',
  }
})

async function saveMeta() {
  savingMeta.value = true
  try {
    await apiFetch(`/api/items/${props.item.id}`, {
      method: 'PUT',
      body: JSON.stringify(metaForm),
    })
    emit('toast', '影片信息已保存')
    emit('updated', props.item.id)
    editOpen.value = false
  } catch (e) {
    emit('toast', e.message)
  } finally {
    savingMeta.value = false
  }
}

async function onCoverUpload(e) {
  const file = e.target.files?.[0]
  if (!file) return
  const fd = new FormData()
  fd.append('file', file)
  try {
    await apiFetch(`/api/items/${props.item.id}/cover`, { method: 'POST', body: fd })
    emit('toast', '封面已更新')
    emit('updated', props.item.id)
  } catch (err) {
    emit('toast', err.message)
  }
}

async function runTmdbSearch() {
  if (!tmdbQuery.value.trim()) return
  tmdbLoading.value = true
  tmdbError.value = ''
  try {
    const params = new URLSearchParams({
      q: tmdbQuery.value.trim(),
      kind: props.item.kind === 'series' ? 'series' : 'movie',
    })
    const res = await apiFetch(`/api/tmdb/search?${params.toString()}`)
    tmdbResults.value = res.results || []
    if (!tmdbResults.value.length) tmdbError.value = '未找到匹配结果，可尝试缩短关键词'
  } catch (err) {
    tmdbError.value = err.message
  } finally {
    tmdbLoading.value = false
  }
}

async function applyTmdb(r) {
  applyingTmdb.value = true
  try {
    await apiFetch(`/api/items/${props.item.id}/tmdb`, {
      method: 'POST',
      body: JSON.stringify({
        tmdb_id: r.tmdb_id,
        title: r.title,
        original_title: r.original_title,
        year: r.year,
        overview: r.overview,
        rating: r.rating,
        poster_path: r.poster_path,
        backdrop_path: r.backdrop_path,
      }),
    })
    emit('toast', `已应用 TMDB 信息：${r.title}`)
    emit('updated', props.item.id)
    editOpen.value = false
  } catch (err) {
    emit('toast', err.message)
  } finally {
    applyingTmdb.value = false
  }
}
</script>

<style scoped>
.detail-panel {
  overflow: hidden;
}
.detail-hero {
  position: relative;
  padding: 28px;
  min-height: 260px;
}
.detail-hero-scrim {
  position: absolute;
  inset: 0;
  background: linear-gradient(180deg, rgba(12,15,22,0.72) 0%, rgba(18,22,32,0.98) 100%);
  backdrop-filter: blur(12px);
}
.close-btn {
  position: absolute;
  top: 16px;
  right: 16px;
  z-index: 2;
  width: 34px;
  height: 34px;
  border-radius: 50%;
  border: 1px solid rgba(255,255,255,0.18);
  background: rgba(0,0,0,0.5);
  color: #fff;
  cursor: pointer;
}
.detail-hero-content {
  position: relative;
  z-index: 1;
  display: flex;
  gap: 24px;
  align-items: flex-end;
}
.detail-poster {
  width: 156px;
  flex-shrink: 0;
  aspect-ratio: 2 / 3;
  border-radius: 12px;
  overflow: hidden;
  border: 1px solid rgba(255,255,255,0.14);
  background: #141926;
  box-shadow: 0 14px 32px rgba(0,0,0,0.55);
}
.detail-poster.wide {
  width: 240px;
  aspect-ratio: 16 / 9;
}
.detail-poster img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.detail-info {
  flex: 1;
  min-width: 0;
}
.detail-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 10px;
}
.tag {
  font-size: 11px;
  padding: 3px 8px;
  border-radius: 6px;
  background: rgba(255,255,255,0.1);
  color: #dbe1ec;
}
.tag.accent {
  background: rgba(229,169,60,0.2);
  color: var(--accent);
  font-weight: 700;
}
.detail-title {
  font-size: 24px;
  font-weight: 700;
  line-height: 1.3;
  margin-bottom: 10px;
}
.detail-overview {
  font-size: 13px;
  color: #b8c2d4;
  line-height: 1.65;
  margin-bottom: 16px;
}
.detail-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}
.big-play {
  padding: 10px 22px;
  font-size: 14px;
}

.edit-box {
  margin: 0 28px 18px;
  padding: 16px;
  background: #0d1018;
  border: 1px solid var(--border);
  border-radius: 14px;
}
.edit-tabs {
  display: flex;
  gap: 8px;
  margin-bottom: 14px;
}
.form-row {
  display: flex;
  gap: 10px;
  align-items: flex-end;
}
.form-actions {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
}
.tmdb-list {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 260px;
  overflow-y: auto;
}
.tmdb-item {
  display: flex;
  align-items: center;
  gap: 12px;
  background: var(--surface);
  padding: 10px;
  border-radius: 10px;
  border: 1px solid var(--border);
}
.tmdb-poster {
  width: 44px;
  height: 66px;
  object-fit: cover;
  border-radius: 6px;
}
.tmdb-meta {
  flex: 1;
  min-width: 0;
}
.tmdb-title {
  font-size: 14px;
  font-weight: 600;
}
.tmdb-ov {
  font-size: 12px;
  color: var(--muted);
  margin-top: 3px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.episodes-section {
  padding: 16px 28px 28px;
}
.episode-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px;
}
.ep-card {
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 11px;
  overflow: hidden;
  cursor: pointer;
  transition: 0.16s;
}
.ep-card:hover, .ep-card.active {
  border-color: var(--border-hover);
}
.ep-thumb {
  position: relative;
  aspect-ratio: 16 / 9;
  background: #0d111a;
}
.ep-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.ep-thumb-ph {
  width: 100%;
  height: 100%;
  display: grid;
  place-items: center;
  color: var(--muted);
  font-size: 20px;
}
.ep-body {
  padding: 9px 11px;
}
.ep-title {
  font-size: 13px;
  font-weight: 600;
}
.ep-sub {
  font-size: 11px;
  color: var(--muted);
  margin-top: 3px;
}

@media (max-width: 680px) {
  .detail-hero-content {
    flex-direction: column;
    align-items: flex-start;
  }
  .detail-poster {
    width: 120px;
  }
}
</style>
