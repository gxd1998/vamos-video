<template>
  <div
    ref="rootEl"
    class="player-backdrop"
    @mousemove="wakeControls"
    @click.self="togglePlay"
  >
    <video
      ref="videoEl"
      class="video-el"
      playsinline
      autoplay
      @loadedmetadata="onLoadedMetadata"
      @progress="onVideoProgress"
      @timeupdate="onTimeUpdate"
      @play="onPlay"
      @pause="onPause"
      @waiting="buffering = true"
      @playing="buffering = false"
      @ended="onEnded"
      @error="onVideoError"
      @click="togglePlay"
    ></video>

    <div v-if="(resolving || buffering) && !errorMsg" class="center-spinner">
      <div class="spinner"></div>
      <span>{{ statusText }}</span>
    </div>

    <div v-if="errorMsg" class="center-spinner" style="max-width:440px;text-align:center">
      <p style="color:#f5b4b4;margin-bottom:12px;line-height:1.5">{{ errorMsg }}</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center">
        <button class="btn btn-primary" @click="resolveAndPlay({ bypassCache: true })">重新嗅探</button>
        <button v-if="resolvedInfo && !usingProxy && resolvedInfo.proxy_url" class="btn" @click="switchToProxy">
          切换服务端代理
        </button>
        <button class="btn" @click="drawerOpen = true">切换源 / 线路</button>
      </div>
    </div>

    <!-- Top HUD -->
    <div class="hud-top" :class="{ hidden: !controlsVisible && playing && !drawerOpen }">
      <div class="hud-top-left">
        <button class="hud-btn" @click="closePlayer">← 返回</button>
        <div class="hud-title-wrap">
          <div class="hud-title">{{ subject.title }}</div>
          <div class="hud-sub">
            第 {{ currentEp.ep_label }} 集<span v-if="currentEp.name_cn || currentEp.name"> · {{ currentEp.name_cn || currentEp.name }}</span>
          </div>
        </div>
      </div>
      <div class="hud-top-right">
        <span class="mode-badge" :class="modeClass">{{ modeLabel }}</span>
        <button
          v-if="playMode !== 'local_cache'"
          class="hud-btn"
          :class="{ 'hud-btn-cached': serverCacheStatus === 'done', 'hud-btn-caching': isServerCaching }"
          :disabled="cachingThis || isServerCaching"
          @click="cacheCurrentEpisode"
          :title="serverCacheStatus === 'done' ? '本集已缓存到本地，点击切换本地秒播' : '将本集缓存到服务器 /data/vamos-cinema/AnimeFlow（边看边缓满15秒也会自动触发）'"
        >
          {{ cacheBtnLabel }}
        </button>
        <button class="hud-btn" @click="drawerOpen = !drawerOpen">
          {{ drawerOpen ? '收起选集' : '选集 / 换源' }}
        </button>
      </div>
    </div>

    <!-- Side Drawer: Episodes + Sources + Lines -->
    <aside v-if="drawerOpen" class="anime-drawer" @click.stop>
      <div class="drawer-head">
        <span>选集与播放源</span>
        <button class="hud-btn" @click="drawerOpen = false">✕</button>
      </div>

      <div class="drawer-section" v-if="matchedSources.length">
        <div class="drawer-label">播放源 ({{ matchedSources.length }})</div>
        <div class="pill-wrap">
          <button
            v-for="s in matchedSources"
            :key="s.source_key"
            class="pill-btn"
            :class="{ active: activeSourceKey === s.source_key }"
            @click="selectSource(s.source_key)"
          >
            {{ s.source_name }}
          </button>
        </div>
      </div>

      <div class="drawer-section" v-if="activeSourceRoads.length">
        <div class="drawer-label">线路</div>
        <div class="pill-wrap">
          <button
            v-for="(rd, rIdx) in activeSourceRoads"
            :key="rIdx"
            class="pill-btn"
            :class="{ active: activeRoadIdx === rIdx }"
            @click="selectRoad(rIdx)"
          >
            {{ rd.name }} ({{ rd.episodes.length }})
          </button>
        </div>
      </div>

      <div class="drawer-section" v-if="playMode !== 'local_cache'">
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button class="pill-btn" @click="resolveAndPlay({ bypassCache: true })">↻ 重新嗅探</button>
          <button
            v-if="resolvedInfo?.proxy_url && !usingProxy"
            class="pill-btn"
            @click="switchToProxy"
          >
            改走服务端代理
          </button>
        </div>
      </div>

      <div class="drawer-section" style="flex:1;min-height:0;display:flex;flex-direction:column">
        <div class="drawer-ep-head">
          <span class="drawer-label">选集 ({{ episodes.length }})</span>
          <button v-if="episodes.length > 1" class="pill-btn" style="padding:2px 8px;font-size:11px" @click="toggleDrawerEpOrder">
            {{ drawerEpDesc ? '↓ 倒序' : '↑ 正序' }}
          </button>
        </div>
        <div v-if="drawerNeedsPagination" class="drawer-range-bar">
          <button
            v-for="rg in drawerEpRanges"
            :key="rg.page"
            class="pill-btn"
            style="padding:3px 7px;font-size:11px"
            :class="{ active: drawerEpPage === rg.page }"
            @click="drawerEpPage = rg.page"
          >
            {{ rg.label }}
          </button>
        </div>
        <div class="ep-drawer-grid">
          <button
            v-for="item in drawerPagedEpisodes"
            :key="item.ep.sort"
            class="ep-cell"
            :class="{
              active: item.origIdx === currentEpIdx,
              cached: item.ep.cache && item.ep.cache.ready,
              done: item.ep.progress && item.ep.progress.completed,
            }"
            @click="switchEpisode(item.origIdx)"
          >
            <span>{{ item.ep.ep_label }}</span>
            <small v-if="item.ep.cache && item.ep.cache.ready" class="local-dot">本地</small>
          </button>
        </div>
      </div>
    </aside>

    <!-- Bottom HUD -->
    <div class="hud-bottom" :class="{ hidden: !controlsVisible && playing && !drawerOpen }">
      <div class="seek-row">
        <span class="time-txt">{{ formatTime(currentTime) }}</span>
        <div class="seek-bars-col">
          <div class="seek-track" ref="seekTrackEl" @click="onSeekClick">
            <div class="seek-bg"></div>
            <div class="seek-buffered" :style="{ width: bufferedPct + '%' }"></div>
            <div class="seek-fill" :style="{ width: progressPct + '%' }">
              <div class="seek-thumb"></div>
            </div>
          </div>
          <div
            class="cache-track"
            :title="cacheBarTooltip"
          >
            <div class="cache-fill" :style="{ width: displayCacheBarPct + '%' }"></div>
          </div>
        </div>
        <span class="time-txt">{{ formatTime(totalDuration) }}</span>
      </div>

      <div class="ctrl-row">
        <div class="ctrl-left">
          <button class="hud-btn primary" @click="togglePlay">{{ playing ? '❚❚ 暂停' : '▶ 播放' }}</button>
          <button class="hud-btn" @click="seekBy(-10)">-10s</button>
          <button class="hud-btn" @click="seekBy(10)">+10s</button>
          <button v-if="currentEpIdx > 0" class="hud-btn" @click="switchEpisode(currentEpIdx - 1)">上一集</button>
          <button v-if="currentEpIdx < episodes.length - 1" class="hud-btn" @click="switchEpisode(currentEpIdx + 1)">下一集</button>
        </div>

        <div class="ctrl-right">
          <div class="vol-wrap">
            <button class="hud-btn" @click="toggleMute">{{ muted || volume === 0 ? '🔇' : '🔊' }}</button>
            <input
              type="range"
              min="0"
              max="1"
              step="0.05"
              :value="muted ? 0 : volume"
              @input="onVolumeChange"
              class="vol-slider"
            />
          </div>
          <select class="hud-select" :value="playbackRate" @change="onRateChange" title="倍速">
            <option v-for="r in [0.75, 1, 1.25, 1.5, 2]" :key="r" :value="r">{{ r }}x</option>
          </select>
          <button class="hud-btn" @click="toggleFullscreen">{{ isFs ? '退出全屏' : '⛶ 全屏' }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import Hls from 'hls.js'
import { apiFetch } from '../api'
import { formatTime } from '../utils'

const props = defineProps({
  subject: { type: Object, required: true },
  episodes: { type: Array, required: true },
  initialEpSort: { type: Number, required: true },
  probedSources: { type: Array, default: () => [] },
  initialSourceKey: { type: String, default: '' },
  initialRoadIdx: { type: Number, default: 0 },
})
const emit = defineEmits(['close', 'progress-saved', 'toast', 'cached-enqueued'])

const rootEl = ref(null)
const videoEl = ref(null)
const seekTrackEl = ref(null)

const currentEpIdx = ref(
  Math.max(0, props.episodes.findIndex((e) => Math.abs(e.sort - props.initialEpSort) < 0.01))
)
const activeSourceKey = ref(props.initialSourceKey || '')
const activeRoadIdx = ref(props.initialRoadIdx || 0)

const playing = ref(false)
const resolving = ref(false)
const buffering = ref(true)
const errorMsg = ref('')
const statusText = ref('正在解析播放源...')
const controlsVisible = ref(true)
const drawerOpen = ref(false)
const drawerEpDesc = ref(false)
const drawerEpPage = ref(1)
const isFs = ref(false)
const cachingThis = ref(false)

const currentTime = ref(0)
const totalDuration = ref(0)
const bufferedPct = ref(0)
const volume = ref(1)
const muted = ref(false)
const playbackRate = ref(1)

const resolvedInfo = ref(null)
const playMode = ref('') // 'local_cache' | 'direct' | 'proxy'
const usingProxy = ref(false)

// Server-side watch-cache state (blue bar below seek track)
const autoCacheOnWatch = ref(true)
const serverCacheStatus = ref('none') // 'none' | 'pending' | 'resolving' | 'downloading' | 'done' | 'failed' | 'cancelled'
const serverCachePct = ref(0)
const serverCacheTaskId = ref(0)
const serverCacheStreamUrl = ref('')

let hlsInstance = null
let hideTimer = null
let cachePollTimer = null
let lastSavedAt = 0
let pendingResumeSec = 0
let pendingExactResumeSec = null
let pendingAutoPlay = true
let manualForceOnline = false
let switchingToLocal = false
let resolveSerial = 0
let watchedPlaySec = 0
let lastPlayTickMs = 0
let autoCacheTriggered = false

const currentEp = computed(() => props.episodes[currentEpIdx.value] || props.episodes[0] || { sort: 1, ep_label: '1' })
const matchedSources = computed(() => (props.probedSources || []).filter((s) => s.matched && s.roads?.length))
const activeSourceObj = computed(() => matchedSources.value.find((s) => s.source_key === activeSourceKey.value) || matchedSources.value[0] || null)
const activeSourceRoads = computed(() => activeSourceObj.value?.roads || [])

const drawerOrderedEpisodes = computed(() => {
  const mapped = (props.episodes || []).map((ep, origIdx) => ({ ep, origIdx }))
  return drawerEpDesc.value ? mapped.reverse() : mapped
})
const drawerPageSize = computed(() => {
  const n = drawerOrderedEpisodes.value.length
  if (n <= 60) return n || 60
  if (n <= 300) return 50
  return 100
})
const drawerNeedsPagination = computed(() => drawerOrderedEpisodes.value.length > 60)
const drawerEpRanges = computed(() => {
  const list = drawerOrderedEpisodes.value
  const size = drawerPageSize.value
  if (!list.length || !drawerNeedsPagination.value) return []
  const ranges = []
  for (let start = 0; start < list.length; start += size) {
    const end = Math.min(start + size, list.length)
    const first = list[start].ep
    const last = list[end - 1].ep
    ranges.push({
      page: Math.floor(start / size) + 1,
      label: first === last ? `${first.ep_label}` : `${first.ep_label}-${last.ep_label}`,
    })
  }
  return ranges
})
const drawerPagedEpisodes = computed(() => {
  const list = drawerOrderedEpisodes.value
  if (!drawerNeedsPagination.value) return list
  const size = drawerPageSize.value
  const maxPage = Math.max(1, Math.ceil(list.length / size))
  const p = Math.min(Math.max(1, drawerEpPage.value), maxPage)
  return list.slice((p - 1) * size, p * size)
})

function syncDrawerPageToCurrent() {
  if (!drawerNeedsPagination.value) {
    drawerEpPage.value = 1
    return
  }
  const pos = drawerOrderedEpisodes.value.findIndex((item) => item.origIdx === currentEpIdx.value)
  drawerEpPage.value = pos >= 0 ? Math.floor(pos / drawerPageSize.value) + 1 : 1
}

function toggleDrawerEpOrder() {
  drawerEpDesc.value = !drawerEpDesc.value
  syncDrawerPageToCurrent()
}

const modeLabel = computed(() => {
  if (playMode.value === 'local_cache') return '本地缓存秒播'
  if (usingProxy.value) return '服务端代理流'
  if (playMode.value === 'direct') return '上游直连'
  return '在线解析'
})
const modeClass = computed(() => (playMode.value === 'local_cache' || playMode.value === 'direct' ? 'direct' : 'transcode'))
const isServerCaching = computed(() => ['pending', 'resolving', 'downloading'].includes(serverCacheStatus.value))
const displayCacheBarPct = computed(() => {
  if (playMode.value === 'local_cache' || serverCacheStatus.value === 'done') return 100
  if (isServerCaching.value) return Math.min(100, Math.max(2, Number(serverCachePct.value || 0)))
  return 0
})
const cacheBtnLabel = computed(() => {
  if (serverCacheStatus.value === 'done') return '✓ 切本地播'
  if (isServerCaching.value) return `↓ 缓存中 ${Math.round(serverCachePct.value || 0)}%`
  if (cachingThis.value) return '加入中...'
  return '↓ 缓存本集'
})
const cacheBarTooltip = computed(() => {
  if (playMode.value === 'local_cache' || serverCacheStatus.value === 'done') {
    return '本集已完整缓存到服务器 /data/vamos-cinema/AnimeFlow（100%）'
  }
  if (isServerCaching.value) {
    return `服务器后台缓存中：${Math.round(serverCachePct.value || 0)}%（/data/vamos-cinema/AnimeFlow）`
  }
  return autoCacheOnWatch.value ? '正常播放满 15 秒后自动缓存到服务器' : '服务端缓存进度条'
})
const progressPct = computed(() => {
  if (!totalDuration.value) return 0
  return Math.min(100, Math.max(0, (currentTime.value / totalDuration.value) * 100))
})

function matchEpisodeUrl(roadEpisodes, epSort) {
  if (!roadEpisodes || !roadEpisodes.length) return ''
  for (const ep of roadEpisodes) {
    const m = String(ep.name || '').match(/(?:第\s*|ep\s*|e\s*)(\d+(?:\.\d+)?)/i) || String(ep.name || '').match(/(\d+(?:\.\d+)?)/)
    if (m && Math.abs(parseFloat(m[1]) - epSort) < 0.01) {
      return ep.url
    }
  }
  const idx = Math.round(epSort) - 1
  if (idx >= 0 && idx < roadEpisodes.length) return roadEpisodes[idx].url
  return roadEpisodes[0]?.url || ''
}

function getCurrentEpisodeSourceUrl() {
  const roads = activeSourceRoads.value
  if (!roads.length) return ''
  const road = roads[activeRoadIdx.value] || roads[0]
  return matchEpisodeUrl(road.episodes, currentEp.value.sort)
}

function destroyHls() {
  if (hlsInstance) {
    try {
      hlsInstance.destroy()
    } catch {}
    hlsInstance = null
  }
  if (videoEl.value) {
    videoEl.value.removeAttribute('src')
    videoEl.value.load()
  }
}

function attachMediaUrl(url, isHls, allowFallbackToProxy, { autoPlay = true, waitSeekBeforePlay = false } = {}) {
  destroyHls()
  const v = videoEl.value
  if (!v || !url) return
  buffering.value = true
  errorMsg.value = ''

  if (isHls) {
    if (Hls.isSupported()) {
      const hls = new Hls({
        enableWorker: true,
        lowLatencyMode: false,
        maxBufferLength: 30,
      })
      hlsInstance = hls
      hls.loadSource(url)
      hls.attachMedia(v)
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        v.playbackRate = playbackRate.value
        if (autoPlay && !waitSeekBeforePlay) {
          v.play().catch(() => {})
        }
      })
      hls.on(Hls.Events.ERROR, (_evt, data) => {
        if (!data.fatal) return
        if (allowFallbackToProxy && resolvedInfo.value?.proxy_url && !usingProxy.value) {
          usingProxy.value = true
          playMode.value = 'proxy'
          statusText.value = '直连受限，自动切至服务端代理...'
          attachMediaUrl(resolvedInfo.value.proxy_url, true, false)
          return
        }
        buffering.value = false
        errorMsg.value = `流播放出错 (${data.details || data.type})，可尝试切换线路或重新嗅探`
      })
    } else if (v.canPlayType('application/vnd.apple.mpegurl')) {
      v.src = url
      if (autoPlay && !waitSeekBeforePlay) v.play().catch(() => {})
    } else {
      errorMsg.value = '当前浏览器不支持 HLS 播放'
    }
  } else {
    v.src = url
    if (autoPlay && !waitSeekBeforePlay) {
      v.play().catch(() => {})
    } else {
      v.load()
    }
  }
}

function switchToLocalCache(taskId, streamUrl = '', { silent = false } = {}) {
  if (!taskId || playMode.value === 'local_cache' || switchingToLocal) return
  const localUrl = streamUrl || `/api/anime/cache/stream/${taskId}`
  const v = videoEl.value
  const resumeSec = Math.max(v?.currentTime || 0, currentTime.value || 0)
  const shouldPlay = v ? (!v.paused && !v.ended) : true
  const prevResolved = resolvedInfo.value

  switchingToLocal = true
  try {
    resolveSerial += 1
    stopCachePolling()
    resolving.value = false
    manualForceOnline = false
    playMode.value = 'local_cache'
    usingProxy.value = false
    serverCacheStatus.value = 'done'
    serverCachePct.value = 100
    serverCacheTaskId.value = taskId
    serverCacheStreamUrl.value = localUrl
    resolvedInfo.value = {
      ...(prevResolved || {}),
      mode: 'local_cache',
      is_hls: false,
      direct_url: localUrl,
      proxy_url: localUrl,
      prefer_proxy: false,
      task_id: taskId,
    }
    pendingResumeSec = 0
    pendingExactResumeSec = resumeSec > 0.2 ? resumeSec : null
    pendingAutoPlay = shouldPlay
    statusText.value = '已缓存完成，切换至本地秒播...'
    attachMediaUrl(localUrl, false, false, {
      autoPlay: shouldPlay,
      waitSeekBeforePlay: pendingExactResumeSec !== null,
    })
    if (!silent) {
      emit('toast', '本集已缓存完成，已自动切换至本地秒播')
    }
  } finally {
    switchingToLocal = false
  }
}

function stopCachePolling() {
  if (cachePollTimer) {
    clearInterval(cachePollTimer)
    cachePollTimer = null
  }
}

async function fetchEpisodeCacheStatus(expectedSerial = resolveSerial) {
  const sid = props.subject?.subject_id
  const ep = currentEp.value
  if (!sid || ep?.sort == null) return
  try {
    const res = await apiFetch(
      `/api/anime/cache/episode?subject_id=${encodeURIComponent(sid)}&ep_sort=${encodeURIComponent(ep.sort)}`
    )
    if (expectedSerial !== resolveSerial) return
    const prevStatus = serverCacheStatus.value
    const wasInProgress = ['pending', 'resolving', 'downloading'].includes(prevStatus)
    autoCacheOnWatch.value = res.auto_cache_on_watch !== false
    serverCacheStatus.value = res.cached ? 'done' : (res.status || 'none')
    serverCachePct.value = res.cached ? 100 : Number(res.progress_pct || 0)
    serverCacheTaskId.value = Number(res.task_id || 0)
    serverCacheStreamUrl.value = res.stream_url || (res.task_id ? `/api/anime/cache/stream/${res.task_id}` : '')
    if (res.cached) {
      if (ep.cache) {
        ep.cache.ready = true
        ep.cache.status = 'done'
        ep.cache.progress_pct = 100
      } else {
        ep.cache = { ready: true, status: 'done', progress_pct: 100 }
      }
      stopCachePolling()
      emit('cached-enqueued')
      const isOnlinePlaying = playMode.value === 'proxy' || playMode.value === 'direct'
      if (isOnlinePlaying && serverCacheTaskId.value > 0 && (wasInProgress || !manualForceOnline)) {
        switchToLocalCache(serverCacheTaskId.value, serverCacheStreamUrl.value)
      }
    } else if (['pending', 'resolving', 'downloading'].includes(serverCacheStatus.value)) {
      startCachePolling(expectedSerial)
    } else {
      stopCachePolling()
    }
  } catch {}
}

function startCachePolling(expectedSerial = resolveSerial) {
  if (cachePollTimer) return
  cachePollTimer = setInterval(() => {
    if (expectedSerial !== resolveSerial) {
      stopCachePolling()
      return
    }
    fetchEpisodeCacheStatus(expectedSerial)
  }, 2000)
}

async function resolveAndPlay(opts = {}) {
  const serial = ++resolveSerial
  const ep = currentEp.value
  stopCachePolling()
  destroyHls()
  errorMsg.value = ''
  resolving.value = true
  buffering.value = true
  cachingThis.value = false
  currentTime.value = 0
  totalDuration.value = 0
  bufferedPct.value = 0
  resolvedInfo.value = null
  playMode.value = ''
  usingProxy.value = false
  manualForceOnline = Boolean(opts.forceOnline)
  pendingExactResumeSec = null
  pendingAutoPlay = true
  serverCacheStatus.value = ep.cache?.ready ? 'done' : 'none'
  serverCachePct.value = ep.cache?.ready ? 100 : 0
  serverCacheTaskId.value = 0
  serverCacheStreamUrl.value = ''
  watchedPlaySec = 0
  lastPlayTickMs = 0
  autoCacheTriggered = false

  fetchEpisodeCacheStatus(serial)

  const prog = ep.progress || {}
  pendingResumeSec = !prog.completed && prog.position_sec > 5 ? Number(prog.position_sec) : 0

  // Ensure an active source is selected
  if (!activeSourceKey.value && matchedSources.value.length) {
    activeSourceKey.value = matchedSources.value[0].source_key
    activeRoadIdx.value = 0
  }

  // Build candidate list: start with active source, then fallback to other matched sources automatically
  const epUrl = getCurrentEpisodeSourceUrl()
  statusText.value = ep.cache?.ready ? '正在加载本地缓存...' : '正在嗅探视频流（首次解析约 2~6 秒）...'

  try {
    const res = await apiFetch('/api/anime/resolve', {
      method: 'POST',
      body: JSON.stringify({
        subject_id: props.subject.subject_id,
        ep_sort: ep.sort,
        source_key: activeSourceKey.value,
        episode_url: epUrl,
        force_online: Boolean(opts.forceOnline),
        bypass_cache: Boolean(opts.bypassCache),
      }),
    })
    if (serial !== resolveSerial) return
    resolvedInfo.value = res
    resolving.value = false

    if (res.mode === 'local_cache') {
      playMode.value = 'local_cache'
      usingProxy.value = false
      serverCacheStatus.value = 'done'
      serverCachePct.value = 100
      if (res.task_id) {
        serverCacheTaskId.value = Number(res.task_id)
        serverCacheStreamUrl.value = res.direct_url || `/api/anime/cache/stream/${res.task_id}`
      }
      stopCachePolling()
      statusText.value = '缓冲本地缓存...'
      attachMediaUrl(res.direct_url, false, false)
      return
    }

    if (!manualForceOnline && serverCacheStatus.value === 'done' && serverCacheTaskId.value > 0) {
      const localUrl = serverCacheStreamUrl.value || `/api/anime/cache/stream/${serverCacheTaskId.value}`
      playMode.value = 'local_cache'
      usingProxy.value = false
      stopCachePolling()
      statusText.value = '缓冲本地缓存...'
      attachMediaUrl(localUrl, false, false)
      return
    }

    const preferProxy = Boolean(res.prefer_proxy || !res.direct_url)
    usingProxy.value = preferProxy
    playMode.value = preferProxy ? 'proxy' : 'direct'
    statusText.value = preferProxy ? '通过服务端代理缓冲中...' : '连接上游播放中...'
    const playUrl = preferProxy ? res.proxy_url : res.direct_url
    attachMediaUrl(playUrl, Boolean(res.is_hls), !preferProxy)
  } catch (e) {
    if (serial !== resolveSerial) return
    resolving.value = false
    buffering.value = false
    errorMsg.value = e.message || '播放源解析失败，请点击右上角「选集 / 换源」切换其他源'
  }
}

function switchToProxy() {
  if (!resolvedInfo.value?.proxy_url) return
  usingProxy.value = true
  playMode.value = 'proxy'
  attachMediaUrl(resolvedInfo.value.proxy_url, Boolean(resolvedInfo.value.is_hls), false)
}

function selectSource(skey) {
  if (activeSourceKey.value === skey) return
  activeSourceKey.value = skey
  activeRoadIdx.value = 0
  resolveAndPlay({ forceOnline: true })
}

function selectRoad(idx) {
  activeRoadIdx.value = idx
  resolveAndPlay({ forceOnline: true })
}

function switchEpisode(idx) {
  if (idx < 0 || idx >= props.episodes.length) return
  saveProgress(true)
  currentEpIdx.value = idx
  syncDrawerPageToCurrent()
  resolveAndPlay()
}

async function enqueueCurrentEpisodeCache({ silent = false } = {}) {
  const serial = resolveSerial
  const ep = currentEp.value
  const sid = props.subject?.subject_id
  if (!sid || !ep) return
  if (!silent) cachingThis.value = true
  try {
    await apiFetch('/api/anime/cache/enqueue', {
      method: 'POST',
      body: JSON.stringify({
        subject_id: sid,
        subject_title: props.subject.title,
        source_key: activeSourceKey.value,
        episodes: [
          {
            ep_sort: ep.sort,
            ep_title: ep.name_cn || ep.name || `第${ep.ep_label}集`,
            episode_url: getCurrentEpisodeSourceUrl(),
            duration_sec: totalDuration.value || 0,
          },
        ],
      }),
    })
    if (serial !== resolveSerial) return
    if (serverCacheStatus.value !== 'done') {
      serverCacheStatus.value = 'downloading'
      if (serverCachePct.value < 2) serverCachePct.value = 2
    }
    startCachePolling(serial)
    if (!silent) {
      emit('toast', `第 ${ep.ep_label} 集已加入服务器缓存队列`)
    }
    emit('cached-enqueued')
  } catch (e) {
    if (!silent) emit('toast', e.message)
  } finally {
    cachingThis.value = false
  }
}

function cacheCurrentEpisode() {
  if (serverCacheStatus.value === 'done' && serverCacheTaskId.value > 0) {
    switchToLocalCache(serverCacheTaskId.value, serverCacheStreamUrl.value)
    return
  }
  enqueueCurrentEpisodeCache({ silent: false })
}

function updateBufferedPct() {
  const v = videoEl.value
  if (!v || !totalDuration.value || !v.buffered || !v.buffered.length) return
  try {
    const cur = v.currentTime || 0
    let end = 0
    for (let i = 0; i < v.buffered.length; i++) {
      const s = v.buffered.start(i)
      const e = v.buffered.end(i)
      if (cur >= s - 1 && cur <= e + 1) {
        end = Math.max(end, e)
      } else if (e > end) {
        end = e
      }
    }
    bufferedPct.value = Math.min(100, Math.max(0, (end / totalDuration.value) * 100))
  } catch {}
}

function onVideoProgress() {
  updateBufferedPct()
}

function onPlay() {
  playing.value = true
  lastPlayTickMs = Date.now()
}

function onLoadedMetadata() {
  const v = videoEl.value
  if (!v) return
  if (Number.isFinite(v.duration) && v.duration > 0) {
    totalDuration.value = v.duration
  }
  v.playbackRate = playbackRate.value
  if (pendingExactResumeSec !== null) {
    const targetSec = totalDuration.value
      ? Math.min(pendingExactResumeSec, Math.max(0, totalDuration.value - 0.5))
      : pendingExactResumeSec
    if (targetSec > 0.2) {
      v.currentTime = targetSec
    }
    const shouldPlay = pendingAutoPlay
    pendingExactResumeSec = null
    pendingAutoPlay = true
    if (shouldPlay) {
      v.play().catch(() => {})
    } else {
      buffering.value = false
    }
    return
  }
  if (pendingResumeSec > 5 && (!totalDuration.value || pendingResumeSec < totalDuration.value - 15)) {
    v.currentTime = pendingResumeSec
  }
  pendingResumeSec = 0
}

function onTimeUpdate() {
  const v = videoEl.value
  if (!v) return
  currentTime.value = v.currentTime || 0
  if (Number.isFinite(v.duration) && v.duration > 0) {
    totalDuration.value = v.duration
  }
  updateBufferedPct()

  const now = Date.now()
  if (playing.value && !v.paused && playMode.value !== 'local_cache') {
    if (lastPlayTickMs > 0) {
      const dt = (now - lastPlayTickMs) / 1000
      if (dt > 0 && dt < 3) watchedPlaySec += dt
    }
    lastPlayTickMs = now
    if (
      !autoCacheTriggered &&
      autoCacheOnWatch.value &&
      watchedPlaySec >= 15 &&
      serverCacheStatus.value === 'none' &&
      props.subject?.subject_id > 0 &&
      getCurrentEpisodeSourceUrl()
    ) {
      autoCacheTriggered = true
      enqueueCurrentEpisodeCache({ silent: true })
    }
  } else {
    lastPlayTickMs = 0
  }

  if (now - lastSavedAt > 10000 && currentTime.value > 5) {
    lastSavedAt = now
    saveProgress(false)
  }
}

function onPause() {
  playing.value = false
  lastPlayTickMs = 0
  saveProgress(true)
}

function onEnded() {
  playing.value = false
  saveProgress(true)
  if (currentEpIdx.value < props.episodes.length - 1) {
    switchEpisode(currentEpIdx.value + 1)
  }
}

function onVideoError() {
  if (resolvedInfo.value?.proxy_url && !usingProxy.value && playMode.value !== 'local_cache') {
    switchToProxy()
    return
  }
  buffering.value = false
  if (!errorMsg.value) {
    errorMsg.value = '视频加载失败，请切换播放源或改走服务端代理'
  }
}

async function saveProgress(force) {
  if (!force && currentTime.value < 5) return
  if (currentTime.value < 2) return
  const ep = currentEp.value
  const roadName = activeSourceRoads.value[activeRoadIdx.value]?.name || ''
  try {
    await apiFetch('/api/anime/progress', {
      method: 'POST',
      body: JSON.stringify({
        subject_id: props.subject.subject_id,
        ep_sort: ep.sort,
        ep_id: ep.ep_id || 0,
        ep_title: ep.name_cn || ep.name || `第${ep.ep_label}集`,
        subject_title: props.subject.title,
        cover_url: props.subject.cover_url || '',
        position_sec: currentTime.value,
        duration_sec: totalDuration.value,
        last_source_key: activeSourceKey.value,
        last_line_name: roadName,
      }),
    })
    emit('progress-saved')
  } catch {}
}

function togglePlay() {
  const v = videoEl.value
  if (!v) return
  if (v.paused) v.play().catch(() => {})
  else v.pause()
}

function seekBy(delta) {
  const v = videoEl.value
  if (!v) return
  v.currentTime = Math.max(0, Math.min(totalDuration.value || v.duration || 0, (v.currentTime || 0) + delta))
}

function onSeekClick(evt) {
  const track = seekTrackEl.value
  const v = videoEl.value
  if (!track || !v || !totalDuration.value) return
  const rect = track.getBoundingClientRect()
  const ratio = Math.min(1, Math.max(0, (evt.clientX - rect.left) / rect.width))
  v.currentTime = ratio * totalDuration.value
}

function toggleMute() {
  const v = videoEl.value
  if (!v) return
  muted.value = !muted.value
  v.muted = muted.value
}

function onVolumeChange(evt) {
  const v = videoEl.value
  volume.value = Number(evt.target.value)
  muted.value = volume.value === 0
  if (v) {
    v.volume = volume.value
    v.muted = muted.value
  }
}

function onRateChange(evt) {
  playbackRate.value = Number(evt.target.value)
  if (videoEl.value) videoEl.value.playbackRate = playbackRate.value
}

function toggleFullscreen() {
  const el = rootEl.value
  if (!el) return
  if (document.fullscreenElement) {
    document.exitFullscreen().catch(() => {})
  } else {
    el.requestFullscreen?.().catch(() => {})
  }
}

function wakeControls() {
  controlsVisible.value = true
  clearTimeout(hideTimer)
  hideTimer = setTimeout(() => {
    if (playing.value && !drawerOpen.value) controlsVisible.value = false
  }, 3000)
}

function closePlayer() {
  saveProgress(true)
  destroyHls()
  if (document.fullscreenElement) {
    document.exitFullscreen().catch(() => {})
  }
  emit('close')
}

function onKeyDown(e) {
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target?.tagName)) return
  if (e.code === 'Space') {
    e.preventDefault()
    togglePlay()
  } else if (e.code === 'ArrowRight') {
    e.preventDefault()
    seekBy(10)
  } else if (e.code === 'ArrowLeft') {
    e.preventDefault()
    seekBy(-10)
  } else if (e.code === 'Escape') {
    if (drawerOpen.value) drawerOpen.value = false
    else closePlayer()
  } else if (e.key === 'f' || e.key === 'F') {
    toggleFullscreen()
  }
}

function onFsChange() {
  isFs.value = Boolean(document.fullscreenElement)
}

onMounted(() => {
  window.addEventListener('keydown', onKeyDown)
  document.addEventListener('fullscreenchange', onFsChange)
  syncDrawerPageToCurrent()
  wakeControls()
  resolveAndPlay()
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeyDown)
  document.removeEventListener('fullscreenchange', onFsChange)
  clearTimeout(hideTimer)
  stopCachePolling()
  destroyHls()
})
</script>

<style scoped>
.player-backdrop {
  position: fixed;
  inset: 0;
  z-index: 120;
  background: #000;
  display: flex;
  align-items: center;
  justify-content: center;
  user-select: none;
}
.video-el {
  width: 100%;
  height: 100%;
  object-fit: contain;
  background: #000;
}
.center-spinner {
  position: absolute;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  color: #e5e7eb;
  font-size: 13px;
  background: rgba(9, 11, 16, 0.78);
  padding: 18px 24px;
  border-radius: 14px;
  border: 1px solid rgba(255, 255, 255, 0.12);
}
.spinner {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  border: 3px solid rgba(255, 255, 255, 0.16);
  border-top-color: var(--accent);
  animation: spin 0.8s linear infinite;
}
@keyframes spin {
  to { transform: rotate(360deg); }
}
.hud-top, .hud-bottom {
  position: absolute;
  left: 0;
  right: 0;
  padding: 16px 22px;
  transition: opacity 0.25s;
  z-index: 10;
}
.hud-top {
  top: 0;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  background: linear-gradient(180deg, rgba(0, 0, 0, 0.82), transparent);
}
.hud-bottom {
  bottom: 0;
  background: linear-gradient(0deg, rgba(0, 0, 0, 0.88), transparent);
}
.hidden {
  opacity: 0;
  pointer-events: none;
}
.hud-top-left, .hud-top-right, .ctrl-left, .ctrl-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.hud-title {
  font-size: 15px;
  font-weight: 700;
}
.hud-sub {
  font-size: 12px;
  color: #cbd5e1;
}
.hud-btn {
  background: rgba(255, 255, 255, 0.12);
  border: 1px solid rgba(255, 255, 255, 0.14);
  color: #fff;
  padding: 6px 12px;
  border-radius: 8px;
  font-size: 13px;
  cursor: pointer;
}
.hud-btn:hover {
  background: rgba(255, 255, 255, 0.22);
}
.hud-btn.primary {
  background: var(--accent);
  color: #090b10;
  border-color: transparent;
  font-weight: 700;
}
.hud-btn-caching {
  background: rgba(56, 189, 248, 0.18);
  border-color: rgba(56, 189, 248, 0.45);
  color: #7dd3fc;
}
.hud-btn-cached {
  background: rgba(86, 194, 136, 0.2);
  border-color: rgba(86, 194, 136, 0.45);
  color: #86efac;
}
.hud-select {
  background: rgba(20, 24, 34, 0.88);
  border: 1px solid rgba(255, 255, 255, 0.18);
  color: #fff;
  padding: 6px 10px;
  border-radius: 8px;
  font-size: 12px;
}
.mode-badge {
  font-size: 11px;
  padding: 4px 9px;
  border-radius: 99px;
  background: rgba(255, 255, 255, 0.14);
  color: #fff;
}
.mode-badge.direct {
  background: rgba(86, 194, 136, 0.22);
  color: #86efac;
  border: 1px solid rgba(86, 194, 136, 0.4);
}
.mode-badge.transcode {
  background: rgba(229, 169, 60, 0.22);
  color: #fcd34d;
  border: 1px solid rgba(229, 169, 60, 0.4);
}
.seek-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}
.time-txt {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: #e5e7eb;
  min-width: 44px;
}
.seek-bars-col {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.seek-track {
  position: relative;
  width: 100%;
  height: 16px;
  display: flex;
  align-items: center;
  cursor: pointer;
}
.seek-bg {
  position: absolute;
  left: 0;
  right: 0;
  height: 5px;
  background: rgba(255, 255, 255, 0.22);
  border-radius: 99px;
  pointer-events: none;
}
.seek-buffered {
  position: absolute;
  left: 0;
  height: 5px;
  background: rgba(255, 255, 255, 0.42);
  border-radius: 99px;
  pointer-events: none;
  transition: width 0.25s linear;
}
.seek-fill {
  height: 5px;
  background: var(--accent);
  border-radius: 99px;
  position: relative;
  z-index: 2;
}
.seek-thumb {
  position: absolute;
  right: -6px;
  top: 50%;
  transform: translateY(-50%);
  width: 13px;
  height: 13px;
  border-radius: 50%;
  background: #fff;
}
.cache-track {
  width: 100%;
  height: 3px;
  background: rgba(56, 189, 248, 0.14);
  border-radius: 99px;
  overflow: hidden;
}
.cache-fill {
  height: 100%;
  background: linear-gradient(90deg, #0ea5e9, #38bdf8);
  border-radius: 99px;
  box-shadow: 0 0 6px rgba(56, 189, 248, 0.55);
  transition: width 0.35s ease;
}
.ctrl-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.vol-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
}
.vol-slider {
  width: 72px;
  accent-color: var(--accent);
}
.anime-drawer {
  position: absolute;
  top: 64px;
  right: 16px;
  bottom: 92px;
  width: min(360px, calc(100vw - 32px));
  background: rgba(14, 18, 28, 0.94);
  backdrop-filter: blur(14px);
  border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 14px;
  padding: 14px;
  z-index: 25;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow: hidden;
}
.drawer-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 14px;
  font-weight: 700;
}
.drawer-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.drawer-label {
  font-size: 12px;
  color: var(--muted);
}
.drawer-ep-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.drawer-range-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  max-height: 76px;
  overflow-y: auto;
  padding-right: 2px;
}
.pill-wrap {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.pill-btn {
  background: rgba(255, 255, 255, 0.08);
  border: 1px solid rgba(255, 255, 255, 0.12);
  color: #e5e7eb;
  padding: 5px 10px;
  border-radius: 8px;
  font-size: 12px;
  cursor: pointer;
}
.pill-btn.active {
  background: var(--accent);
  color: #090b10;
  border-color: transparent;
  font-weight: 700;
}
.ep-drawer-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 6px;
  overflow-y: auto;
  padding-right: 4px;
}
.ep-cell {
  background: rgba(255, 255, 255, 0.07);
  border: 1px solid rgba(255, 255, 255, 0.1);
  color: #fff;
  padding: 8px 4px;
  border-radius: 8px;
  font-size: 12px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
}
.ep-cell.active {
  background: var(--accent);
  color: #090b10;
  border-color: transparent;
  font-weight: 700;
}
.ep-cell.done:not(.active) {
  opacity: 0.55;
}
.local-dot {
  font-size: 10px;
  color: #86efac;
}
.ep-cell.active .local-dot {
  color: #064e3b;
}
</style>
