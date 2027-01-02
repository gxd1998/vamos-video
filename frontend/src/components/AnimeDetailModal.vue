<template>
  <div class="modal-mask" @click.self="$emit('close')">
    <div class="modal-panel anime-detail-panel">
      <div v-if="loading" class="empty-state" style="padding:48px 0">加载番剧详情中...</div>
      <div v-else-if="err" class="empty-state" style="padding:48px 0;color:#f5b4b4">
        {{ err }}
        <div style="margin-top:14px;display:flex;gap:8px;justify-content:center">
          <button class="btn btn-primary" @click="retryLoad">↻ 重试</button>
          <button class="btn" @click="$emit('close')">关闭</button>
        </div>
      </div>

      <template v-else-if="detail">
        <!-- Header -->
        <div class="detail-top">
          <div class="detail-poster">
            <img v-if="detail.cover_url" :src="detail.cover_url" :alt="detail.title" />
            <div v-else class="poster-placeholder">{{ detail.title }}</div>
          </div>

          <div class="detail-info">
            <div class="detail-head-row">
              <div>
                <h2>{{ detail.title }}</h2>
                <div v-if="detail.original_title && detail.original_title !== detail.title" class="orig-title">
                  {{ detail.original_title }}
                </div>
              </div>
              <button class="btn" @click="$emit('close')">✕</button>
            </div>

            <div class="meta-pills">
              <span v-if="detail.score" class="meta-chip gold">★ {{ detail.score }}</span>
              <span v-if="detail.rank" class="meta-chip">Bangumi #{{ detail.rank }}</span>
              <span v-if="detail.air_date" class="meta-chip">{{ detail.air_date }}</span>
              <span v-if="detail.total_episodes" class="meta-chip">共 {{ detail.total_episodes }} 集</span>
              <span v-for="t in (detail.tags || []).slice(0, 6)" :key="t" class="meta-chip muted">{{ t }}</span>
            </div>

            <p v-if="detail.summary" class="detail-summary">{{ detail.summary }}</p>

            <div class="action-row">
              <button class="btn btn-primary" :disabled="!detail.episodes?.length" @click="playResume">
                ▶ {{ resumeLabel }}
              </button>
              <button
                class="btn"
                :class="{ 'btn-followed': follow.followed }"
                :disabled="followBusy"
                @click="toggleFollow"
              >
                {{ follow.followed ? '♥ 已追番' : '♡ 追番' }}
              </button>
              <button
                v-if="follow.followed"
                class="btn"
                :class="{ 'btn-autocache': follow.auto_cache }"
                :disabled="followBusy"
                @click="toggleAutoCache"
                title="开启后，服务器每2小时自动检查更新并将新集缓存到 /data/vamos-cinema/AnimeFlow"
              >
                {{ follow.auto_cache ? '⚡ 自动缓存：开' : '⚡ 自动缓存：关' }}
              </button>
              <button
                class="btn"
                :disabled="seasonCaching || !detail.episodes?.length"
                @click="cacheWholeSeason"
              >
                {{ seasonCaching ? '加入中...' : '↓ 缓存全部已播集' }}
              </button>
            </div>
          </div>
        </div>

        <!-- Source Probing Section -->
        <div class="source-box">
          <div class="source-box-head">
            <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
              <strong>可用播放源</strong>
              <span class="section-sub">
                <template v-if="probing">
                  正在并发探测播放源{{ probeTotal > 0 ? ` (${probedSources.length} / ${probeTotal})` : '...' }}{{ matchedSources.length ? ` · 已命中 ${matchedSources.length} 个` : '' }}
                </template>
                <template v-else>
                  匹配成功 {{ matchedSources.length }} / {{ probedSources.length }} 个源
                </template>
              </span>
            </div>
            <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
              <input
                class="input"
                style="width:165px;padding:5px 10px;font-size:12px"
                v-model="customKeyword"
                placeholder="换关键词搜源..."
                @keyup.enter="probeSources({ refresh: true })"
              />
              <button class="btn" :disabled="probing" @click="probeSources({ refresh: true })">↻ 重搜源</button>
              <button
                v-if="hasPrivateToken"
                class="btn"
                :class="{ 'btn-primary': includePrivateSources }"
                :disabled="probing"
                title="默认跳过私密源（如 Hanime1）以提速，点击可包含私密源重新探测"
                @click="togglePrivateProbe"
              >
                {{ includePrivateSources ? '🔒 已含私密源' : '🔒 +搜私密源' }}
              </button>
            </div>
          </div>

          <div v-if="matchedSources.length" class="source-pills">
            <button
              v-for="s in matchedSources"
              :key="s.source_key"
              class="btn"
              :class="{ 'btn-primary': activeSourceKey === s.source_key }"
              @click="selectSource(s.source_key)"
            >
              {{ s.source_name }}
              <span style="opacity:0.75;font-size:11px">({{ s.roads?.[0]?.episodes?.length || 0 }}集)</span>
            </button>
          </div>
          <div v-else-if="!probing" class="section-sub" style="padding:6px 0">
            暂未自动匹配到可用源，可尝试在右侧输入简称（如去掉季数/副标题）重新搜源，或在「设置 → 番剧源管理」同步并启用更多规则。
          </div>

          <!-- Candidate override + Lines -->
          <div v-if="activeSource" class="source-sub-row">
            <div class="line-pills" v-if="activeSource.roads?.length">
              <span class="section-sub">线路：</span>
              <button
                v-for="(rd, idx) in activeSource.roads"
                :key="idx"
                class="btn"
                style="padding:4px 10px;font-size:12px"
                :class="{ 'btn-primary': activeRoadIdx === idx }"
                @click="activeRoadIdx = idx"
              >
                {{ rd.name }} ({{ rd.episodes.length }})
              </button>
            </div>
            <div v-if="activeSource.candidates?.length > 1" style="display:flex;align-items:center;gap:6px">
              <span class="section-sub">匹配项：</span>
              <select
                class="input"
                style="padding:4px 8px;font-size:12px;max-width:220px"
                :value="activeSource.matched_source"
                @change="switchCandidate($event.target.value)"
              >
                <option v-for="c in activeSource.candidates" :key="c.source" :value="c.source">
                  {{ c.name }}
                </option>
              </select>
            </div>
          </div>
        </div>

        <!-- Episodes Grid -->
        <div class="eps-section">
          <div class="section-header" style="margin-bottom:10px;flex-wrap:wrap;gap:8px">
            <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
              <h3 style="font-size:15px">剧集列表 ({{ displayEpisodes.length }})</h3>
              <span class="section-sub">标绿「本地」表示已缓存在服务器，点播零延迟</span>
            </div>
            <div v-if="displayEpisodes.length > 1" class="ep-tools">
              <div v-if="needsPagination" class="ep-jump-wrap">
                <input
                  v-model="jumpEpInput"
                  type="number"
                  min="1"
                  class="input ep-jump-input"
                  placeholder="跳至集数"
                  @keyup.enter="jumpToEpisode"
                />
                <button class="btn ep-tool-btn" @click="jumpToEpisode">定位</button>
              </div>
              <button class="btn ep-tool-btn" @click="toggleEpOrder">
                {{ epDesc ? '↓ 倒序' : '↑ 正序' }}
              </button>
            </div>
          </div>

          <div v-if="needsPagination" class="ep-range-bar">
            <button
              v-for="rg in epRanges"
              :key="rg.page"
              class="ep-range-pill"
              :class="{ active: epPage === rg.page }"
              @click="epPage = rg.page"
            >
              {{ rg.label }}
            </button>
          </div>

          <div class="ep-grid">
            <div
              v-for="ep in pagedEpisodes"
              :key="ep.sort"
              class="ep-card"
              :class="{
                cached: ep.cache?.ready,
                watched: ep.progress?.completed,
                current: detail.resume_ep_sort === ep.sort && ep.progress?.updated_at > 0,
                highlighted: highlightedEpSort !== null && Math.abs(highlightedEpSort - ep.sort) < 0.01,
              }"
              @click="openPlayer(ep)"
            >
              <div class="ep-card-top">
                <span class="ep-num">第 {{ ep.ep_label }} 集</span>
                <div style="display:flex;align-items:center;gap:4px">
                  <span v-if="ep.cache?.ready" class="ep-tag local">本地</span>
                  <span v-else-if="ep.cache && ['pending','resolving','downloading'].includes(ep.cache.status)" class="ep-tag busy">
                    {{ Math.round(ep.cache.progress_pct || 0) }}%
                  </span>
                  <button
                    v-else
                    class="ep-dl-btn"
                    title="缓存本集到服务器"
                    @click.stop="cacheSingleEpisode(ep)"
                  >
                    ↓
                  </button>
                </div>
              </div>
              <div class="ep-name" :title="ep.name_cn || ep.name">
                {{ ep.name_cn || ep.name || (ep.airdate ? ep.airdate : `EP ${ep.ep_label}`) }}
              </div>
              <div v-if="ep.progress?.percent > 0" class="progress-bar" style="position:static;margin-top:6px;border-radius:99px">
                <div class="progress-bar-fill" :style="{ width: ep.progress.percent + '%' }"></div>
              </div>
            </div>
          </div>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { apiFetch, getPrivateToken } from '../api'

const props = defineProps({
  subjectId: { type: Number, required: true },
})
const emit = defineEmits(['close', 'play', 'toast', 'updated'])

const loading = ref(true)
const err = ref('')
const detail = ref(null)
const follow = ref({ followed: false, status: '', auto_cache: false, preferred_source_key: '' })
const followBusy = ref(false)
const seasonCaching = ref(false)

const probing = ref(false)
const probeTotal = ref(0)
const probedSources = ref([])
const activeSourceKey = ref('')
const activeRoadIdx = ref(0)
const userPickedSource = ref(false)
const customKeyword = ref('')
const includePrivateSources = ref(false)
const hasPrivateToken = computed(() => Boolean(getPrivateToken()))
let probeAbortCtrl = null

const epDesc = ref(false)
const epPage = ref(1)
const initialPageSynced = ref(false)
const jumpEpInput = ref('')
const highlightedEpSort = ref(null)
let highlightTimer = null

const matchedSources = computed(() =>
  probedSources.value
    .filter((s) => s.matched && s.roads?.length)
    .sort((a, b) => (a.priority ?? 100) - (b.priority ?? 100))
)
const activeSource = computed(() => matchedSources.value.find((s) => s.source_key === activeSourceKey.value) || matchedSources.value[0] || null)

const displayEpisodes = computed(() => {
  if (detail.value?.episodes?.length) return detail.value.episodes
  // Fallback: if Bangumi has no episode list (e.g. movie/OVA), synthesize from matched source road
  const rd = activeSource.value?.roads?.[activeRoadIdx.value]
  if (!rd?.episodes?.length) return []
  return rd.episodes.map((e, idx) => ({
    ep_id: 0,
    sort: idx + 1,
    ep_label: String(idx + 1),
    name: e.name,
    name_cn: e.name,
    airdate: '',
    progress: { position_sec: 0, duration_sec: 0, percent: 0, completed: false, updated_at: 0 },
    cache: null,
  }))
})

const sortedEpisodes = computed(() => {
  const list = displayEpisodes.value
  return epDesc.value ? [...list].reverse() : list
})

const epPageSize = computed(() => {
  const n = sortedEpisodes.value.length
  if (n <= 60) return n || 60
  if (n <= 300) return 50
  return 100
})

const needsPagination = computed(() => sortedEpisodes.value.length > 60)

const epRanges = computed(() => {
  const list = sortedEpisodes.value
  const size = epPageSize.value
  if (!list.length || !needsPagination.value) return []
  const ranges = []
  for (let start = 0; start < list.length; start += size) {
    const end = Math.min(start + size, list.length)
    const first = list[start]
    const last = list[end - 1]
    ranges.push({
      page: Math.floor(start / size) + 1,
      label: first === last ? `${first.ep_label}` : `${first.ep_label}-${last.ep_label}`,
    })
  }
  return ranges
})

const pagedEpisodes = computed(() => {
  const list = sortedEpisodes.value
  if (!needsPagination.value) return list
  const size = epPageSize.value
  const maxPage = Math.max(1, Math.ceil(list.length / size))
  const p = Math.min(Math.max(1, epPage.value), maxPage)
  const start = (p - 1) * size
  return list.slice(start, start + size)
})

function syncPageToSort(targetSort) {
  if (!needsPagination.value || targetSort == null) {
    epPage.value = 1
    return
  }
  const idx = sortedEpisodes.value.findIndex((e) => Math.abs(e.sort - targetSort) < 0.01)
  if (idx >= 0) {
    epPage.value = Math.floor(idx / epPageSize.value) + 1
  } else {
    epPage.value = 1
  }
}

function toggleEpOrder() {
  epDesc.value = !epDesc.value
  epPage.value = 1
}

function jumpToEpisode() {
  const target = parseFloat(String(jumpEpInput.value || '').trim())
  if (!Number.isFinite(target)) return
  const idx = sortedEpisodes.value.findIndex((e) => Math.abs(e.sort - target) < 0.01)
  if (idx < 0) {
    emit('toast', `未找到第 ${target} 集`)
    return
  }
  epPage.value = Math.floor(idx / epPageSize.value) + 1
  highlightedEpSort.value = sortedEpisodes.value[idx].sort
  clearTimeout(highlightTimer)
  highlightTimer = setTimeout(() => {
    highlightedEpSort.value = null
  }, 2500)
}

const resumeLabel = computed(() => {
  const rs = detail.value?.resume_ep_sort
  if (!rs) return '开始播放'
  const ep = displayEpisodes.value.find((e) => Math.abs(e.sort - rs) < 0.01)
  if (ep?.progress?.updated_at > 0) return `继续第 ${ep.ep_label} 集`
  return `播放第 ${ep?.ep_label || rs} 集`
})

async function loadDetail() {
  loading.value = true
  err.value = ''
  try {
    const res = await apiFetch(`/api/anime/subject/${props.subjectId}`)
    detail.value = res
    follow.value = res.follow || { followed: false, status: '', auto_cache: false, preferred_source_key: '' }
    if (!customKeyword.value) customKeyword.value = res.title_cn || res.title || ''
    if (!initialPageSynced.value && res.resume_ep_sort) {
      initialPageSynced.value = true
      syncPageToSort(res.resume_ep_sort)
    }
  } catch (e) {
    err.value = e.message || '加载番剧详情失败'
  } finally {
    loading.value = false
  }
}

function togglePrivateProbe() {
  includePrivateSources.value = !includePrivateSources.value
  probeSources({ refresh: true })
}

async function probeSources(opts = {}) {
  if (probeAbortCtrl) {
    try {
      probeAbortCtrl.abort()
    } catch {}
  }
  const ctrl = new AbortController()
  probeAbortCtrl = ctrl
  probing.value = true
  probeTotal.value = 0
  probedSources.value = []
  activeSourceKey.value = ''
  activeRoadIdx.value = 0
  userPickedSource.value = false

  try {
    const params = new URLSearchParams()
    const kw = customKeyword.value.trim()
    if (kw) params.set('keyword', kw)
    if (includePrivateSources.value) params.set('include_private', '1')
    if (opts.refresh) params.set('refresh', '1')
    const qs = params.toString() ? `?${params.toString()}` : ''

    const headers = {}
    const pt = getPrivateToken()
    if (pt) headers['X-Private-Token'] = pt

    const resp = await fetch(`/api/anime/subject/${props.subjectId}/sources/stream${qs}`, {
      credentials: 'same-origin',
      headers,
      signal: ctrl.signal,
    })
    if (!resp.ok || !resp.body) {
      // Fallback to standard JSON endpoint
      const res = await apiFetch(`/api/anime/subject/${props.subjectId}/sources${qs}`)
      if (ctrl.signal.aborted) return
      probedSources.value = res.sources || []
      probeTotal.value = probedSources.value.length
      if (matchedSources.value.length) {
        const pref = follow.value.preferred_source_key
        const foundPref = pref && matchedSources.value.find((s) => s.source_key === pref)
        activeSourceKey.value = foundPref ? foundPref.source_key : matchedSources.value[0].source_key
      }
      return
    }

    const reader = resp.body.getReader()
    const decoder = new TextDecoder()
    let buf = ''
    const pref = follow.value.preferred_source_key

    const handleLine = (line) => {
      const trimmed = line.trim()
      if (!trimmed) return
      let msg
      try {
        msg = JSON.parse(trimmed)
      } catch {
        return
      }
      if (msg.type === 'meta') {
        probeTotal.value = Number(msg.total || 0)
      } else if (msg.type === 'source' && msg.source) {
        const item = msg.source
        probedSources.value = [...probedSources.value, item]
        if (item.matched && item.roads?.length && !userPickedSource.value) {
          const curObj = matchedSources.value.find((s) => s.source_key === activeSourceKey.value)
          const curIsPref = Boolean(pref && curObj && curObj.source_key === pref)
          const itemIsPref = Boolean(pref && item.source_key === pref)
          const itemHigherPrio = !curObj || (item.priority ?? 100) < (curObj.priority ?? 100)
          if (itemIsPref || (!curIsPref && itemHigherPrio)) {
            activeSourceKey.value = item.source_key
            activeRoadIdx.value = 0
          }
        }
      }
    }

    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      if (ctrl.signal.aborted) return
      buf += decoder.decode(value, { stream: true })
      let nlIdx
      while ((nlIdx = buf.indexOf('\n')) >= 0) {
        handleLine(buf.slice(0, nlIdx))
        buf = buf.slice(nlIdx + 1)
      }
    }
    if (buf.trim()) handleLine(buf)
  } catch (e) {
    if (e?.name === 'AbortError') return
    emit('toast', e.message || '探测播放源失败')
  } finally {
    if (probeAbortCtrl === ctrl) {
      probing.value = false
    }
  }
}

function selectSource(skey) {
  userPickedSource.value = true
  activeSourceKey.value = skey
  activeRoadIdx.value = 0
}

async function switchCandidate(sourceVal) {
  if (!activeSource.value) return
  try {
    const res = await apiFetch(
      `/api/anime/source-chapters?source_key=${encodeURIComponent(activeSource.value.source_key)}&source_val=${encodeURIComponent(sourceVal)}`
    )
    activeSource.value.matched_source = sourceVal
    activeSource.value.roads = res.roads || []
    activeRoadIdx.value = 0
    emit('toast', `已切换匹配项（${activeSource.value.roads.length} 条线路）`)
  } catch (e) {
    emit('toast', e.message)
  }
}

async function toggleFollow() {
  if (!detail.value) return
  followBusy.value = true
  try {
    if (follow.value.followed) {
      await apiFetch(`/api/anime/follows/${props.subjectId}`, { method: 'DELETE' })
      follow.value.followed = false
      follow.value.auto_cache = false
      emit('toast', '已取消追番')
    } else {
      await apiFetch('/api/anime/follows', {
        method: 'POST',
        body: JSON.stringify({
          subject_id: props.subjectId,
          title: detail.value.title,
          title_cn: detail.value.title_cn || '',
          cover_url: detail.value.cover_url || '',
          total_episodes: detail.value.total_episodes || 0,
          status: 'watching',
          preferred_source_key: activeSourceKey.value || '',
        }),
      })
      follow.value.followed = true
      emit('toast', '已加入我的追番')
    }
    emit('updated')
  } catch (e) {
    emit('toast', e.message)
  } finally {
    followBusy.value = false
  }
}

async function toggleAutoCache() {
  if (!detail.value || !follow.value.followed) return
  followBusy.value = true
  try {
    const next = !follow.value.auto_cache
    await apiFetch('/api/anime/follows', {
      method: 'POST',
      body: JSON.stringify({
        subject_id: props.subjectId,
        title: detail.value.title,
        title_cn: detail.value.title_cn || '',
        cover_url: detail.value.cover_url || '',
        total_episodes: detail.value.total_episodes || 0,
        status: follow.value.status || 'watching',
        auto_cache: next,
        preferred_source_key: activeSourceKey.value || '',
      }),
    })
    follow.value.auto_cache = next
    emit('toast', next ? '已开启新集自动缓存' : '已关闭自动缓存')
    emit('updated')
  } catch (e) {
    emit('toast', e.message)
  } finally {
    followBusy.value = false
  }
}

function matchEpisodeUrl(epSort) {
  const rd = activeSource.value?.roads?.[activeRoadIdx.value]
  if (!rd?.episodes?.length) return ''
  for (const ep of rd.episodes) {
    const m = String(ep.name || '').match(/(?:第\s*|ep\s*|e\s*)(\d+(?:\.\d+)?)/i) || String(ep.name || '').match(/(\d+(?:\.\d+)?)/)
    if (m && Math.abs(parseFloat(m[1]) - epSort) < 0.01) return ep.url
  }
  const idx = Math.round(epSort) - 1
  return idx >= 0 && idx < rd.episodes.length ? rd.episodes[idx].url : ''
}

async function cacheSingleEpisode(ep) {
  try {
    await apiFetch('/api/anime/cache/enqueue', {
      method: 'POST',
      body: JSON.stringify({
        subject_id: props.subjectId,
        subject_title: detail.value.title,
        source_key: activeSourceKey.value || '',
        episodes: [
          {
            ep_sort: ep.sort,
            ep_title: ep.name_cn || ep.name || `第${ep.ep_label}集`,
            episode_url: matchEpisodeUrl(ep.sort),
          },
        ],
      }),
    })
    emit('toast', `第 ${ep.ep_label} 集已加入服务器缓存队列`)
    await loadDetail()
    emit('updated')
  } catch (e) {
    emit('toast', e.message)
  }
}

async function cacheWholeSeason() {
  if (!detail.value) return
  seasonCaching.value = true
  const today = new Date().toISOString().slice(0, 10)
  const epsToCache = displayEpisodes.value
    .filter((ep) => !ep.cache?.ready && (!ep.airdate || ep.airdate <= today))
    .map((ep) => ({
      ep_sort: ep.sort,
      ep_title: ep.name_cn || ep.name || `第${ep.ep_label}集`,
      episode_url: matchEpisodeUrl(ep.sort),
    }))
  if (!epsToCache.length) {
    seasonCaching.value = false
    emit('toast', '所有已播集数均已缓存完毕')
    return
  }
  if (epsToCache.length > 30) {
    const ok = window.confirm(
      `本番共找到 ${epsToCache.length} 集未缓存的已播剧集，全部加入服务器缓存将占用较多磁盘空间与下载时间，确定继续吗？`
    )
    if (!ok) {
      seasonCaching.value = false
      return
    }
  }
  try {
    await apiFetch('/api/anime/cache/enqueue', {
      method: 'POST',
      body: JSON.stringify({
        subject_id: props.subjectId,
        subject_title: detail.value.title,
        source_key: activeSourceKey.value || '',
        episodes: epsToCache,
      }),
    })
    emit('toast', `已将 ${epsToCache.length} 集加入服务端缓存队列`)
    await loadDetail()
    emit('updated')
  } catch (e) {
    emit('toast', e.message)
  } finally {
    seasonCaching.value = false
  }
}

function playResume() {
  const rs = detail.value?.resume_ep_sort
  const ep = displayEpisodes.value.find((e) => Math.abs(e.sort - rs) < 0.01) || displayEpisodes.value[0]
  if (ep) openPlayer(ep)
}

function openPlayer(ep) {
  if (!ep.cache?.ready && !matchedSources.value.length) {
    emit('toast', probing.value ? '正在探测播放源，请稍候 2 秒...' : '当前没有可用播放源，请先重搜源或检查源配置')
    return
  }
  emit('play', {
    subject: detail.value,
    episodes: displayEpisodes.value,
    initialEpSort: ep.sort,
    probedSources: probedSources.value,
    initialSourceKey: activeSourceKey.value,
    initialRoadIdx: activeRoadIdx.value,
  })
}

defineExpose({ reload: loadDetail })

async function retryLoad() {
  await loadDetail()
  if (detail.value) {
    probeSources()
  }
}

onMounted(async () => {
  await retryLoad()
})

onBeforeUnmount(() => {
  if (probeAbortCtrl) {
    try {
      probeAbortCtrl.abort()
    } catch {}
  }
})
</script>

<style scoped>
.anime-detail-panel {
  max-width: 960px;
  width: 95vw;
  max-height: 90vh;
  overflow-y: auto;
  padding: 24px;
}
.detail-top {
  display: flex;
  gap: 20px;
  margin-bottom: 20px;
}
@media (max-width: 680px) {
  .detail-top {
    flex-direction: column;
  }
}
.detail-poster {
  width: 175px;
  flex-shrink: 0;
  aspect-ratio: 3 / 4.2;
  border-radius: 12px;
  overflow: hidden;
  background: var(--surface-2);
  border: 1px solid var(--border);
}
.detail-poster img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.detail-info {
  flex: 1;
  min-width: 0;
}
.detail-head-row {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 10px;
}
.detail-head-row h2 {
  font-size: 20px;
  line-height: 1.3;
}
.orig-title {
  font-size: 12px;
  color: var(--muted);
  margin-top: 3px;
}
.meta-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 12px;
}
.meta-chip {
  font-size: 12px;
  padding: 3px 9px;
  border-radius: 99px;
  background: rgba(255, 255, 255, 0.07);
  color: #e5e7eb;
}
.meta-chip.gold {
  background: rgba(229, 169, 60, 0.18);
  color: var(--accent);
  font-weight: 700;
}
.meta-chip.muted {
  color: var(--muted);
}
.detail-summary {
  font-size: 13px;
  color: #cbd5e1;
  line-height: 1.65;
  margin-bottom: 16px;
  max-height: 110px;
  overflow-y: auto;
}
.action-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.btn-followed {
  background: rgba(224, 93, 93, 0.16);
  color: #fca5a5;
  border-color: rgba(224, 93, 93, 0.4);
}
.btn-autocache {
  background: rgba(86, 194, 136, 0.18);
  color: #86efac;
  border-color: rgba(86, 194, 136, 0.4);
}
.source-box {
  background: rgba(255, 255, 255, 0.03);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 14px;
  margin-bottom: 20px;
}
.source-box-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.source-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 10px;
}
.source-sub-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding-top: 8px;
  border-top: 1px solid var(--border);
}
.line-pills {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.ep-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.ep-jump-wrap {
  display: flex;
  align-items: center;
  gap: 4px;
}
.ep-jump-input {
  width: 88px;
  padding: 4px 8px;
  font-size: 12px;
}
.ep-tool-btn {
  padding: 4px 10px;
  font-size: 12px;
}
.ep-range-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 12px;
}
.ep-range-pill {
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid var(--border);
  color: #cbd5e1;
  padding: 4px 10px;
  border-radius: 99px;
  font-size: 12px;
  cursor: pointer;
  transition: 0.15s;
}
.ep-range-pill:hover {
  border-color: var(--accent);
  color: #fff;
}
.ep-range-pill.active {
  background: var(--accent);
  border-color: transparent;
  color: #090b10;
  font-weight: 700;
}
.ep-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 10px;
}
.ep-card {
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 10px 11px;
  cursor: pointer;
  transition: 0.16s;
}
.ep-card.highlighted {
  border-color: #38bdf8;
  box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.35);
}
.ep-card:hover {
  border-color: var(--accent);
  transform: translateY(-1px);
}
.ep-card.current {
  border-color: var(--accent);
  background: rgba(229, 169, 60, 0.08);
}
.ep-card.watched {
  opacity: 0.72;
}
.ep-card-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
}
.ep-num {
  font-size: 13px;
  font-weight: 700;
}
.ep-name {
  font-size: 11px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ep-tag {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 99px;
}
.ep-tag.local {
  background: rgba(86, 194, 136, 0.22);
  color: #86efac;
}
.ep-tag.busy {
  background: rgba(229, 169, 60, 0.22);
  color: #fcd34d;
}
.ep-dl-btn {
  background: rgba(255, 255, 255, 0.08);
  border: none;
  color: #cbd5e1;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  font-size: 12px;
  cursor: pointer;
}
.ep-dl-btn:hover {
  background: var(--accent);
  color: #090b10;
}
</style>
