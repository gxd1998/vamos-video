<template>
  <div class="anime-hub">
    <!-- Sub-Tabs inside 番剧 Channel -->
    <div class="hub-tabs-bar">
      <div class="hub-tabs">
        <button class="nav-tab" :class="{ active: subTab === 'calendar' }" @click="switchTab('calendar')">
          📅 每日放送
        </button>
        <button class="nav-tab" :class="{ active: subTab === 'follows' }" @click="switchTab('follows')">
          ♥ 我的追番 ({{ follows.length }})
        </button>
        <button class="nav-tab" :class="{ active: subTab === 'history' }" @click="switchTab('history')">
          🕒 观看历史 ({{ historyItems.length }})
        </button>
        <button class="nav-tab" :class="{ active: subTab === 'trending' }" @click="switchTab('trending')">
          🔥 热门排行
        </button>
        <button class="nav-tab" :class="{ active: subTab === 'search' }" @click="switchTab('search')">
          🔍 在线搜番
        </button>
        <button class="nav-tab" :class="{ active: subTab === 'local' }" @click="switchTab('local')">
          💾 本地番剧 ({{ localItems.length }})
        </button>
        <button class="nav-tab" :class="{ active: subTab === 'cache' }" @click="switchTab('cache')">
          ⬇ 缓存队列 ({{ activeCacheCount > 0 ? `${activeCacheCount} 进行中` : cacheStats.cached_files || 0 }})
        </button>
      </div>

      <div v-if="subTab === 'search'" class="hub-search-bar">
        <input
          class="input"
          style="width:240px"
          v-model="onlineQuery"
          placeholder="输入番剧中文/日文名搜索..."
          @keyup.enter="runOnlineSearch(1)"
        />
        <button class="btn btn-primary" :disabled="busy" @click="runOnlineSearch(1)">搜 Bangumi</button>
        <button class="btn" :disabled="busy" @click="runDirectSourceSearch">直搜播放源</button>
      </div>

      <div v-else-if="subTab === 'trending'" style="display:flex;gap:6px">
        <button class="btn" :class="{ 'btn-primary': trendingSort === 'heat' }" @click="loadTrending('heat', 1)">
          热门追番
        </button>
        <button class="btn" :class="{ 'btn-primary': trendingSort === 'rank' }" @click="loadTrending('rank', 1)">
          高分排行
        </button>
      </div>
    </div>

    <!-- 1. Daily Calendar -->
    <section v-if="subTab === 'calendar'">
      <div class="weekday-bar">
        <button
          v-for="d in calendarDays"
          :key="d.weekday"
          class="btn"
          :class="{ 'btn-primary': activeWeekday === d.weekday }"
          @click="activeWeekday = d.weekday"
        >
          {{ d.cn }}<span v-if="d.weekday === todayWeekday"> · 今天</span> ({{ d.items.length }})
        </button>
      </div>

      <div v-if="busy && !calendarDays.length" class="empty-state">正在加载 Bangumi 每日放送...</div>
      <div v-else-if="!currentDayItems.length" class="empty-state">暂无放送条目</div>
      <div v-else class="media-grid">
        <div
          v-for="a in currentDayItems"
          :key="a.subject_id"
          class="media-card"
          @click="openSubject(a.subject_id)"
        >
          <div class="poster-box">
            <img v-if="a.cover_url" :src="a.cover_url" :alt="a.title" loading="lazy" />
            <div v-else class="poster-placeholder">{{ a.title }}</div>
            <span v-if="a.followed" class="pill-tl" style="background:rgba(224,93,93,0.9);color:#fff">♥ 已追</span>
            <span v-if="a.score" class="pill-tr">★ {{ a.score }}</span>
          </div>
          <div class="card-body">
            <div class="card-title">{{ a.title }}</div>
            <div class="card-meta">{{ a.air_date || a.original_title || '连载中' }}</div>
          </div>
        </div>
      </div>
    </section>

    <!-- 2. My Follows -->
    <section v-else-if="subTab === 'follows'">
      <div v-if="!follows.length" class="empty-state">
        你还没有追番。去「每日放送」「热门排行」或「在线搜番」挑一部点击「♡ 追番」吧！
      </div>
      <div v-else class="media-grid">
        <div
          v-for="f in follows"
          :key="f.subject_id"
          class="media-card"
          @click="openSubject(f.subject_id)"
        >
          <div class="poster-box">
            <img v-if="f.cover_url" :src="f.cover_url" :alt="f.title" loading="lazy" />
            <div v-else class="poster-placeholder">{{ f.title }}</div>
            <span v-if="f.auto_cache" class="pill-tl" style="background:rgba(86,194,136,0.88);color:#062816;font-weight:700">
              ⚡ 自动缓存
            </span>
            <span v-if="f.cached_count > 0" class="pill-tr">已缓存 {{ f.cached_count }} 集</span>
            <div v-if="f.progress && f.progress.percent > 0" class="progress-bar">
              <div class="progress-bar-fill" :style="{ width: f.progress.percent + '%' }"></div>
            </div>
          </div>
          <div class="card-body">
            <div class="card-title">{{ f.title }}</div>
            <div class="card-meta">
              <template v-if="f.progress">
                看到第 {{ formatEp(f.progress.ep_sort) }} 集 · {{ Math.round(f.progress.percent) }}%
              </template>
              <template v-else>
                尚未观看<span v-if="f.total_episodes"> · 共 {{ f.total_episodes }} 集</span>
              </template>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- 2.5 Watch History (Per-User Aggregated) -->
    <section v-else-if="subTab === 'history'">
      <div class="history-top-bar">
        <div>
          <strong>{{ currentUser?.display_name || currentUser?.username || '当前账号' }}</strong>
          <span class="section-sub"> 的专属番剧观看历史 · 共 {{ historyItems.length }} 部</span>
          <span v-if="!privateUnlocked && currentUser?.can_access_private" class="section-sub">
            （私密源记录需解锁顶部 🔒 私密后显示）
          </span>
        </div>
        <div style="display:flex;gap:8px;align-items:center">
          <button class="btn" :disabled="historyBusy" @click="loadHistory">↻ 刷新</button>
          <button
            v-if="historyItems.length"
            class="btn btn-danger-soft"
            :disabled="historyBusy"
            @click="clearAllHistory"
          >
            🗑 清空历史
          </button>
        </div>
      </div>

      <div v-if="historyBusy && !historyItems.length" class="empty-state">加载观看历史中...</div>
      <div v-else-if="!historyItems.length" class="empty-state">
        暂无观看记录。开始播放任意在线或本地番剧后，进度会自动按当前账号记录在这里。
      </div>
      <div v-else class="media-grid">
        <div
          v-for="h in historyItems"
          :key="`${h.kind}-${h.kind === 'online' ? h.subject_id : h.item_id}`"
          class="media-card history-card"
          @click="openHistoryItem(h)"
        >
          <div class="poster-box">
            <img
              v-if="h.cover_url"
              :src="h.kind === 'local' ? withPt(h.cover_url) : h.cover_url"
              :alt="h.title"
              loading="lazy"
            />
            <div v-else class="poster-placeholder">{{ h.title }}</div>

            <span v-if="h.is_private" class="pill-tl" style="background:rgba(224,93,93,0.9);color:#fff">🔒 私密</span>
            <span v-else-if="h.kind === 'local'" class="pill-tl">💾 本地</span>
            <span v-else-if="h.followed" class="pill-tl" style="background:rgba(224,93,93,0.9);color:#fff">♥ 已追</span>

            <button
              class="history-del-btn"
              title="删除此部观看记录"
              @click.stop="removeHistoryItem(h)"
            >✕</button>

            <span
              v-if="h.completed"
              class="pill-br"
              style="background:rgba(86,194,136,0.9);color:#062816;font-weight:700"
            >✓ 已看完</span>
            <span
              v-else-if="h.cached_count > 0"
              class="pill-br"
              style="background:rgba(56,189,248,0.88);color:#062030;font-weight:700"
            >本地 {{ h.cached_count }} 集</span>

            <div v-if="h.percent > 0" class="progress-bar">
              <div
                class="progress-bar-fill"
                :style="{ width: h.percent + '%', background: h.completed ? '#56c288' : undefined }"
              ></div>
            </div>
          </div>

          <div class="card-body">
            <div class="card-title">{{ h.title }}</div>
            <div class="card-meta">
              <template v-if="h.kind === 'online'">
                <template v-if="h.completed">
                  第 {{ formatEp(h.ep_sort) }} 集已看完
                </template>
                <template v-else>
                  看到第 {{ formatEp(h.ep_sort) }} 集 · {{ formatTime(h.position_sec) }}<span v-if="h.duration_sec"> / {{ formatTime(h.duration_sec) }}</span>
                </template>
              </template>
              <template v-else>
                <template v-if="h.completed">
                  {{ h.ep_title || `第 ${formatEp(h.ep_sort)} 集` }} 已看完
                </template>
                <template v-else>
                  {{ h.ep_title || `第 ${formatEp(h.ep_sort)} 集` }} · {{ formatTime(h.position_sec) }}
                </template>
              </template>
            </div>
            <div class="card-meta history-time-row">
              <span>{{ formatWatchedAt(h.updated_at) }}</span>
              <span v-if="h.watched_episodes > 1"> · 已看 {{ h.watched_episodes }} 集</span>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- 3. Trending / Ranking -->
    <section v-else-if="subTab === 'trending'">
      <div v-if="busy" class="empty-state">加载 Bangumi 榜单中...</div>
      <div v-else class="media-grid">
        <div
          v-for="a in trendingItems"
          :key="a.subject_id"
          class="media-card"
          @click="openSubject(a.subject_id)"
        >
          <div class="poster-box">
            <img v-if="a.cover_url" :src="a.cover_url" :alt="a.title" loading="lazy" />
            <div v-else class="poster-placeholder">{{ a.title }}</div>
            <span v-if="a.rank" class="pill-tl">#{{ a.rank }}</span>
            <span v-if="a.score" class="pill-tr">★ {{ a.score }}</span>
          </div>
          <div class="card-body">
            <div class="card-title">{{ a.title }}</div>
            <div class="card-meta">
              {{ a.air_date || '' }}<span v-if="a.total_episodes"> · {{ a.total_episodes }} 集</span>
            </div>
          </div>
        </div>
      </div>
      <div v-if="trendingItems.length" class="pager-row">
        <button class="btn" :disabled="trendingPage <= 1 || busy" @click="loadTrending(trendingSort, trendingPage - 1)">← 上一页</button>
        <span class="section-sub">第 {{ trendingPage }} 页</span>
        <button class="btn" :disabled="busy" @click="loadTrending(trendingSort, trendingPage + 1)">下一页 →</button>
      </div>
    </section>

    <!-- 4. Online Search -->
    <section v-else-if="subTab === 'search'">
      <div v-if="busy" class="empty-state">搜索中...</div>

      <!-- Direct Source Search Results -->
      <template v-else-if="directSourceResults.length">
        <div class="section-header">
          <h3>播放源直搜结果「{{ onlineQuery }}」</h3>
          <button class="btn" @click="directSourceResults = []">返回 Bangumi 搜索</button>
        </div>
        <div v-for="grp in directSourceResults" :key="grp.source_key" class="direct-src-group">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
            <strong>{{ grp.source_name }} ({{ grp.items.length }})</strong>
            <span v-if="grp.error" style="color:#f5b4b4;font-size:12px">{{ grp.error }}</span>
          </div>
          <div v-if="grp.items.length" style="display:flex;flex-wrap:wrap;gap:8px">
            <button
              v-for="it in grp.items"
              :key="it.source"
              class="btn"
              @click="openDirectSourcePlay(grp.source_key, grp.source_name, it)"
            >
              {{ it.name }}
            </button>
          </div>
          <div v-else class="section-sub">无结果</div>
        </div>
      </template>

      <!-- Bangumi Search Results -->
      <template v-else>
        <div v-if="!searchItems.length" class="empty-state">
          在上方输入番剧名搜索 Bangumi 条目，或点击「直搜播放源」直接检索各动漫站。
        </div>
        <div v-else class="media-grid">
          <div
            v-for="a in searchItems"
            :key="a.subject_id"
            class="media-card"
            @click="openSubject(a.subject_id)"
          >
            <div class="poster-box">
              <img v-if="a.cover_url" :src="a.cover_url" :alt="a.title" loading="lazy" />
              <div v-else class="poster-placeholder">{{ a.title }}</div>
              <span v-if="a.followed" class="pill-tl" style="background:rgba(224,93,93,0.9);color:#fff">♥ 已追</span>
              <span v-if="a.score" class="pill-tr">★ {{ a.score }}</span>
            </div>
            <div class="card-body">
              <div class="card-title">{{ a.title }}</div>
              <div class="card-meta">{{ a.air_date || a.original_title }}</div>
            </div>
          </div>
        </div>
      </template>
    </section>

    <!-- 5. Local Animation Library (Original /data/jellyfin/media/animation) -->
    <section v-else-if="subTab === 'local'">
      <div v-if="!localItems.length" class="empty-state">本地番剧目录（/data/jellyfin/media/animation）暂无影片</div>
      <div v-else class="media-grid">
        <div
          v-for="item in localItems"
          :key="item.id"
          class="media-card"
          @click="$emit('open-local-item', item.id)"
        >
          <div class="poster-box">
            <img v-if="item.cover_url" :src="withPt(item.cover_url)" :alt="item.title" loading="lazy" />
            <div v-else class="poster-placeholder">{{ item.title }}</div>
            <span class="pill-tl">
              {{ item.file_count > 1 ? `共 ${item.file_count} 集` : '本地番剧' }}
            </span>
            <span v-if="item.rating" class="pill-tr">★ {{ item.rating }}</span>
            <div v-if="item.progress && item.progress.percent > 0 && !item.progress.completed" class="progress-bar">
              <div class="progress-bar-fill" :style="{ width: item.progress.percent + '%' }"></div>
            </div>
          </div>
          <div class="card-body">
            <div class="card-title">{{ item.title }}</div>
            <div class="card-meta">
              <span v-if="item.year">{{ item.year }} · </span>
              <span>{{ formatTime(item.total_duration) || '本地番剧' }}</span>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- 6. Server Cache Download Queue -->
    <section v-else-if="subTab === 'cache'">
      <div class="cache-stats-bar">
        <div>
          <strong>存储目录：</strong><code>{{ cacheStats.cache_dir || '/data/vamos-cinema/AnimeFlow' }}</code>
        </div>
        <div class="section-sub">
          已缓存 {{ cacheStats.cached_files || 0 }} 集（{{ formatBytes(cacheStats.cached_bytes) }} / {{ cacheStats.max_gb || 100 }} GB 上限，超限自动清最早） · 磁盘剩余 {{ formatBytes(cacheStats.disk_free_bytes) }}
        </div>
        <button class="btn" @click="loadCacheTasks">↻ 刷新</button>
      </div>

      <div v-if="!cacheTasks.length" class="empty-state">
        暂无服务端缓存任务。在任意番剧详情页点击单集「↓」或「缓存全部已播集」即可后台下载到服务器。
      </div>
      <div v-else class="cache-list">
        <div v-for="t in cacheTasks" :key="t.id" class="cache-row">
          <div class="cache-info">
            <div class="cache-title">
              <span class="clickable" @click="openSubject(t.subject_id)">{{ t.subject_title }}</span>
              <span class="section-sub"> · 第 {{ formatEp(t.ep_sort) }} 集 {{ t.ep_title }}</span>
            </div>
            <div class="cache-meta">
              <span class="status-pill" :class="t.status">{{ statusLabel(t.status) }}</span>
              <span v-if="t.source_key" class="section-sub">源: {{ t.source_key }}</span>
              <span v-if="t.file_size > 0" class="section-sub">{{ formatBytes(t.file_size) }}</span>
              <span v-if="t.error_msg" style="color:#f5b4b4;font-size:12px">{{ t.error_msg }}</span>
            </div>
            <div v-if="['resolving','downloading'].includes(t.status)" class="progress-bar" style="position:static;margin-top:6px;height:5px;border-radius:99px">
              <div class="progress-bar-fill" :style="{ width: (t.progress_pct || 5) + '%' }"></div>
            </div>
          </div>
          <div class="cache-actions">
            <button v-if="['pending','resolving','downloading'].includes(t.status)" class="btn" @click="cancelCache(t.id)">取消</button>
            <button v-if="['failed','cancelled'].includes(t.status)" class="btn btn-primary" @click="retryCache(t.id)">重试</button>
            <button class="btn btn-danger-soft" @click="deleteCache(t.id)">删除</button>
          </div>
        </div>
      </div>
    </section>

    <!-- Anime Detail Modal -->
    <AnimeDetailModal
      v-if="selectedSubjectId"
      ref="detailModalRef"
      :subject-id="selectedSubjectId"
      @close="selectedSubjectId = null"
      @play="onStartAnimePlay"
      @updated="onAnimeDataUpdated"
      @toast="$emit('toast', $event)"
    />

    <!-- Anime Fullscreen Player -->
    <AnimePlayerModal
      v-if="animePlayerState"
      :subject="animePlayerState.subject"
      :episodes="animePlayerState.episodes"
      :initial-ep-sort="animePlayerState.initialEpSort"
      :probed-sources="animePlayerState.probedSources"
      :initial-source-key="animePlayerState.initialSourceKey"
      :initial-road-idx="animePlayerState.initialRoadIdx"
      @close="onAnimePlayerClose"
      @progress-saved="onAnimeProgressSaved"
      @cached-enqueued="loadCacheTasks"
      @toast="$emit('toast', $event)"
    />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { apiFetch, withPt } from '../api'
import { formatTime } from '../utils'
import AnimeDetailModal from './AnimeDetailModal.vue'
import AnimePlayerModal from './AnimePlayerModal.vue'

const props = defineProps({
  localItems: { type: Array, default: () => [] },
  externalQuery: { type: String, default: '' },
  openSubjectRequest: { type: Number, default: 0 },
  privateUnlocked: { type: Boolean, default: false },
  currentUser: { type: Object, default: null },
})
const emit = defineEmits(['open-local-item', 'toast', 'progress-saved', 'consumed-subject'])

const subTab = ref('calendar')
const busy = ref(false)
const historyBusy = ref(false)

const calendarDays = ref([])
const todayWeekday = ((new Date().getDay() + 6) % 7) + 1
const activeWeekday = ref(todayWeekday)

const follows = ref([])
const historyItems = ref([])
const trendingSort = ref('heat')
const trendingPage = ref(1)
const trendingItems = ref([])

const onlineQuery = ref('')
const searchItems = ref([])
const directSourceResults = ref([])

const cacheTasks = ref([])
const cacheStats = ref({})

const selectedSubjectId = ref(null)
const detailModalRef = ref(null)
const animePlayerState = ref(null)

let cachePollTimer = null

const currentDayItems = computed(() => {
  const found = calendarDays.value.find((d) => d.weekday === activeWeekday.value)
  return found ? found.items : []
})

const activeCacheCount = computed(() =>
  cacheTasks.value.filter((t) => ['pending', 'resolving', 'downloading'].includes(t.status)).length
)

function formatEp(s) {
  const n = Number(s)
  return Number.isInteger(n) ? String(n) : String(n)
}

function formatWatchedAt(ts) {
  const sec = Number(ts || 0)
  if (!sec) return ''
  const now = Date.now()
  const ms = sec * 1000
  const diffMin = Math.floor((now - ms) / 60000)
  if (diffMin < 1) return '刚刚'
  if (diffMin < 60) return `${diffMin} 分钟前`
  const d = new Date(ms)
  const today = new Date()
  const pad = (n) => String(n).padStart(2, '0')
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`
  const isSameDay = (a, b) =>
    a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()
  if (isSameDay(d, today)) return `今天 ${hm}`
  const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1)
  if (isSameDay(d, yesterday)) return `昨天 ${hm}`
  if (d.getFullYear() === today.getFullYear()) {
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hm}`
  }
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

function formatBytes(b) {
  const n = Number(b || 0)
  if (n < 1024) return `${n} B`
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`
  return `${(n / 1024 ** 3).toFixed(2)} GB`
}

function statusLabel(st) {
  const map = {
    pending: '排队中',
    resolving: '嗅探源中',
    downloading: '缓存下载中',
    done: '已缓存',
    failed: '失败',
    cancelled: '已取消',
  }
  return map[st] || st
}

async function loadCalendar() {
  busy.value = true
  try {
    const res = await apiFetch('/api/anime/calendar')
    calendarDays.value = res.days || []
  } catch (e) {
    emit('toast', e.message)
  } finally {
    busy.value = false
  }
}

async function loadFollows() {
  try {
    const res = await apiFetch('/api/anime/follows')
    follows.value = res.items || []
  } catch {}
}

async function loadHistory() {
  historyBusy.value = true
  try {
    const res = await apiFetch('/api/anime/history?limit=120')
    historyItems.value = res.items || []
  } catch (e) {
    if (subTab.value === 'history') emit('toast', e.message)
  } finally {
    historyBusy.value = false
  }
}

function openHistoryItem(h) {
  if (h.kind === 'online' && h.subject_id > 0) {
    openSubject(h.subject_id)
  } else if (h.kind === 'local' && h.item_id > 0) {
    emit('open-local-item', h.item_id)
  }
}

async function removeHistoryItem(h) {
  try {
    if (h.kind === 'online') {
      await apiFetch(`/api/anime/history/online/${h.subject_id}`, { method: 'DELETE' })
    } else {
      await apiFetch(`/api/anime/history/local/${h.item_id}`, { method: 'DELETE' })
    }
    historyItems.value = historyItems.value.filter(
      (x) => !(x.kind === h.kind && (h.kind === 'online' ? x.subject_id === h.subject_id : x.item_id === h.item_id))
    )
    emit('progress-saved')
    emit('toast', `已移除「${h.title}」的观看记录`)
  } catch (e) {
    emit('toast', e.message)
  }
}

async function clearAllHistory() {
  if (!window.confirm('确认清空当前账号的全部番剧观看历史？此操作不影响其他账号和本地缓存文件。')) return
  try {
    await apiFetch('/api/anime/history', { method: 'DELETE' })
    historyItems.value = []
    emit('progress-saved')
    emit('toast', '已清空番剧观看历史')
  } catch (e) {
    emit('toast', e.message)
  }
}

async function loadTrending(sort, page) {
  trendingSort.value = sort
  trendingPage.value = page
  busy.value = true
  try {
    const res = await apiFetch(`/api/anime/trending?sort=${encodeURIComponent(sort)}&page=${page}&limit=24`)
    trendingItems.value = res.items || []
  } catch (e) {
    emit('toast', e.message)
  } finally {
    busy.value = false
  }
}

async function runOnlineSearch(page = 1) {
  const q = onlineQuery.value.trim()
  if (!q) return
  directSourceResults.value = []
  busy.value = true
  try {
    const res = await apiFetch(`/api/anime/search?q=${encodeURIComponent(q)}&page=${page}&limit=24`)
    searchItems.value = res.items || []
  } catch (e) {
    emit('toast', e.message)
  } finally {
    busy.value = false
  }
}

async function runDirectSourceSearch() {
  const q = onlineQuery.value.trim()
  if (!q) return
  busy.value = true
  try {
    const res = await apiFetch(`/api/anime/source-search?q=${encodeURIComponent(q)}`)
    directSourceResults.value = res.results || []
  } catch (e) {
    emit('toast', e.message)
  } finally {
    busy.value = false
  }
}

async function openDirectSourcePlay(sourceKey, sourceName, item) {
  try {
    const res = await apiFetch(
      `/api/anime/source-chapters?source_key=${encodeURIComponent(sourceKey)}&source_val=${encodeURIComponent(item.source)}`
    )
    const roads = res.roads || []
    if (!roads.length) {
      emit('toast', '该条目暂无可用剧集线路')
      return
    }
    const syntheticEps = roads[0].episodes.map((e, i) => ({
      ep_id: 0,
      sort: i + 1,
      ep_label: String(i + 1),
      name: e.name,
      name_cn: e.name,
      progress: { position_sec: 0, duration_sec: 0, percent: 0, completed: false, updated_at: 0 },
      cache: null,
    }))
    animePlayerState.value = {
      subject: { subject_id: 0, title: item.name, cover_url: '' },
      episodes: syntheticEps,
      initialEpSort: 1,
      probedSources: [
        {
          source_key: sourceKey,
          source_name: sourceName,
          matched: true,
          matched_title: item.name,
          matched_source: item.source,
          roads,
        },
      ],
      initialSourceKey: sourceKey,
      initialRoadIdx: 0,
    }
  } catch (e) {
    emit('toast', e.message)
  }
}

async function loadCacheTasks() {
  try {
    const res = await apiFetch('/api/anime/cache/tasks')
    cacheTasks.value = res.tasks || []
    cacheStats.value = res.stats || {}
  } catch {}
}

async function cancelCache(id) {
  try {
    await apiFetch(`/api/anime/cache/tasks/${id}/cancel`, { method: 'POST' })
    await loadCacheTasks()
  } catch (e) {
    emit('toast', e.message)
  }
}

async function retryCache(id) {
  try {
    await apiFetch(`/api/anime/cache/tasks/${id}/retry`, { method: 'POST' })
    await loadCacheTasks()
  } catch (e) {
    emit('toast', e.message)
  }
}

async function deleteCache(id) {
  try {
    await apiFetch(`/api/anime/cache/tasks/${id}`, { method: 'DELETE' })
    await loadCacheTasks()
    emit('toast', '已删除缓存文件')
  } catch (e) {
    emit('toast', e.message)
  }
}

function switchTab(tab) {
  subTab.value = tab
  if (tab === 'calendar' && !calendarDays.value.length) loadCalendar()
  if (tab === 'follows') loadFollows()
  if (tab === 'history') loadHistory()
  if (tab === 'trending' && !trendingItems.value.length) loadTrending(trendingSort.value, 1)
  if (tab === 'cache') loadCacheTasks()
}

function openSubject(sid) {
  selectedSubjectId.value = sid
}

function onStartAnimePlay(payload) {
  animePlayerState.value = payload
}

function onAnimeDataUpdated() {
  loadFollows()
  loadHistory()
  loadCacheTasks()
  if (calendarDays.value.length) loadCalendar()
}

function onAnimeProgressSaved() {
  loadFollows()
  loadHistory()
  emit('progress-saved')
}

function onAnimePlayerClose() {
  animePlayerState.value = null
  detailModalRef.value?.reload?.()
  loadFollows()
  loadHistory()
  emit('progress-saved')
}

watch(
  () => props.externalQuery,
  (val) => {
    const q = (val || '').trim()
    if (q) {
      onlineQuery.value = q
      subTab.value = 'search'
      runOnlineSearch(1)
    }
  }
)

watch(
  () => props.openSubjectRequest,
  (sid) => {
    if (sid > 0) {
      selectedSubjectId.value = sid
      emit('consumed-subject')
    }
  },
  { immediate: true }
)

watch(
  () => props.privateUnlocked,
  () => {
    loadHistory()
  }
)

watch(
  () => props.currentUser?.id,
  () => {
    loadFollows()
    loadHistory()
  }
)

onMounted(async () => {
  await Promise.all([loadCalendar(), loadFollows(), loadHistory(), loadCacheTasks()])
  cachePollTimer = setInterval(() => {
    if (activeCacheCount.value > 0 || subTab.value === 'cache') {
      loadCacheTasks()
    }
  }, 4000)
})

onBeforeUnmount(() => {
  clearInterval(cachePollTimer)
})
</script>

<style scoped>
.hub-tabs-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 18px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border);
}
.hub-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.hub-search-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.weekday-bar {
  display: flex;
  gap: 8px;
  overflow-x: auto;
  padding-bottom: 10px;
  margin-bottom: 14px;
}
.weekday-bar .btn {
  white-space: nowrap;
  flex-shrink: 0;
}
.pager-row {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: 12px;
  margin-top: 24px;
}
.direct-src-group {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 14px;
  margin-bottom: 12px;
}
.cache-stats-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 12px 16px;
  margin-bottom: 14px;
  font-size: 13px;
}
.cache-stats-bar code {
  background: rgba(255, 255, 255, 0.06);
  padding: 2px 6px;
  border-radius: 5px;
  font-size: 12px;
}
.cache-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.cache-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 12px 16px;
}
.cache-info {
  flex: 1;
  min-width: 240px;
}
.cache-title {
  font-size: 14px;
  font-weight: 600;
  margin-bottom: 4px;
}
.clickable {
  cursor: pointer;
}
.clickable:hover {
  color: var(--accent);
}
.cache-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.status-pill {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 99px;
  background: rgba(255, 255, 255, 0.08);
}
.status-pill.done {
  background: rgba(86, 194, 136, 0.2);
  color: #86efac;
}
.status-pill.downloading, .status-pill.resolving {
  background: rgba(229, 169, 60, 0.2);
  color: #fcd34d;
}
.status-pill.failed {
  background: rgba(224, 93, 93, 0.2);
  color: #fca5a5;
}
.cache-actions {
  display: flex;
  gap: 6px;
}
.history-top-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 12px 16px;
  margin-bottom: 14px;
  font-size: 13px;
}
.history-card .poster-box {
  position: relative;
}
.history-del-btn {
  position: absolute;
  top: 8px;
  right: 8px;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  border: 1px solid rgba(255, 255, 255, 0.2);
  background: rgba(9, 11, 16, 0.78);
  color: #e5e7eb;
  font-size: 12px;
  line-height: 1;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  opacity: 0.78;
  transition: opacity 0.15s, background 0.15s;
}
.history-card:hover .history-del-btn {
  opacity: 1;
}
.history-del-btn:hover {
  background: rgba(224, 93, 93, 0.92);
  border-color: rgba(224, 93, 93, 0.95);
  color: #fff;
}
.pill-br {
  position: absolute;
  right: 8px;
  bottom: 10px;
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 6px;
  background: rgba(9, 11, 16, 0.82);
  color: #fff;
}
.history-time-row {
  margin-top: 2px;
  font-size: 11px;
  opacity: 0.75;
}
</style>
