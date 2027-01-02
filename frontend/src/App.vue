<template>
  <!-- Checking Auth -->
  <div v-if="authChecking" class="empty-state" style="min-height:100vh;display:grid;place-items:center">
    加载中...
  </div>

  <!-- Login Gate -->
  <LoginView v-else-if="!currentUser" @logged-in="onLoggedIn" />

  <!-- Main Cinema App -->
  <div v-else>
    <!-- Top Navbar -->
    <header class="navbar">
      <div class="nav-left">
        <div class="brand" @click="selectLib('anime')">
          <div class="brand-icon">影</div>
          <span class="brand-name">方隅影院</span>
        </div>
        <nav class="nav-tabs">
          <button class="nav-tab" :class="{ active: activeLib === 'all' }" @click="selectLib('all')">
            全部
          </button>
          <button
            v-for="lib in libraries"
            :key="lib.key"
            class="nav-tab"
            :class="{ active: activeLib === lib.key, private: lib.is_private }"
            @click="selectLib(lib.key)"
          >
            {{ lib.is_private ? '🔒 ' : '' }}{{ lib.label }}<template v-if="lib.key !== 'anime' || lib.item_count > 0"> ({{ lib.item_count }})</template>
          </button>
          <button
            v-if="comicBuckets.total_count > 0 || comics.length > 0 || unlocked"
            class="nav-tab"
            :class="{ active: activeLib === 'comics', private: comicsHasPrivateOnly }"
            @click="selectLib('comics')"
          >
            {{ comicsHasPrivateOnly ? '🔒 ' : '' }}漫画 ({{ comicBuckets.total_count || comics.length }})
          </button>
        </nav>
      </div>

      <div class="nav-right">
        <form role="search" autocomplete="off" @submit.prevent style="position:relative;display:inline-flex;align-items:center">
          <input
            class="search-box"
            type="search"
            name="cinema_filter_q"
            autocomplete="off"
            autocapitalize="off"
            spellcheck="false"
            :readonly="searchReadonly"
            v-model="searchQuery"
            :placeholder="activeLib === 'anime' ? '搜索在线/本地番剧...' : '搜索片名 / 番号 / 番剧...'"
            @mousedown="searchReadonly = false"
            @focus="searchReadonly = false"
            @blur="searchReadonly = true"
            @input="debouncedLoadItems"
          />
          <button
            v-if="searchQuery"
            type="button"
            title="清空搜索"
            @click="clearSearch"
            style="position:absolute;right:8px;background:none;border:none;color:var(--muted);cursor:pointer;font-size:13px;padding:2px 4px"
          >✕</button>
        </form>
        <button v-if="activeLib !== 'anime' && activeLib !== 'comics'" class="btn" @click="toggleSort" title="切换排序">
          {{ sortBy === 'recent' ? '按最新' : '按片名' }}
        </button>
        <button v-if="currentUser.is_admin" class="btn" :disabled="scanStatus.running" @click="triggerScan">
          {{ scanStatus.running ? '扫描中...' : '↻ 扫描' }}
        </button>
        <button
          v-if="currentUser.can_access_private"
          class="btn"
          :class="{ 'btn-danger-soft': unlocked }"
          @click="onPrivateBtnClick"
        >
          {{ unlocked ? '🔓 上锁' : '🔒 私密' }}
        </button>
        <button class="btn" @click="modalMode = 'settings'" title="设置">⚙</button>
        <button class="btn" @click="logout" :title="`当前账号：${currentUser.display_name}，点击退出`">
          👤 {{ currentUser.display_name }} · 退出
        </button>
      </div>
    </header>

    <main class="container">
      <!-- Continue Watching (Local + Online Anime merged) -->
      <section v-if="(continueList.length || animeContinueList.length) && activeLib === 'all' && !searchQuery.trim()">
        <div class="section-header">
          <h2>继续观看</h2>
          <span class="section-sub">{{ currentUser.display_name }} 的专属进度 · 多端实时同步</span>
        </div>
        <div class="continue-grid">
          <!-- Online Anime Continue Cards -->
          <div
            v-for="ac in animeContinueList"
            :key="`anime-${ac.subject_id}`"
            class="continue-card"
            @click="openAnimeFromContinue(ac.subject_id)"
          >
            <div class="thumb-box">
              <img v-if="ac.cover_url" :src="ac.cover_url" loading="lazy" />
              <div class="play-overlay"><div class="play-circle">▶</div></div>
              <span class="badge-top-right">在线追番</span>
              <div class="progress-bar">
                <div class="progress-bar-fill" :style="{ width: ac.percent + '%' }"></div>
              </div>
            </div>
            <div class="card-body">
              <div class="card-title">
                {{ ac.subject_title }} · 第 {{ Number.isInteger(ac.ep_sort) ? ac.ep_sort : ac.ep_sort }} 集
              </div>
              <div class="card-meta">
                看到 {{ formatTime(ac.position_sec) }}<span v-if="ac.duration_sec"> / {{ formatTime(ac.duration_sec) }}</span>
              </div>
            </div>
          </div>

          <!-- Local Media Continue Cards -->
          <div
            v-for="c in continueList"
            :key="c.file_id"
            class="continue-card"
            @click="quickResume(c)"
          >
            <div class="thumb-box">
              <img v-if="c.thumb_url" :src="withPt(c.thumb_url)" loading="lazy" />
              <div class="play-overlay"><div class="play-circle">▶</div></div>
              <button class="remove-prog-btn" title="移除记录" @click.stop="removeProgress(c.file_id)">✕</button>
              <span v-if="formatResolution(c.width, c.height)" class="badge-top-right">
                {{ formatResolution(c.width, c.height) }}
              </span>
              <div class="progress-bar">
                <div class="progress-bar-fill" :style="{ width: c.percent + '%' }"></div>
              </div>
            </div>
            <div class="card-body">
              <div class="card-title">
                {{ c.title }}<span v-if="c.file_count > 1"> · {{ c.episode_title }}</span>
              </div>
              <div class="card-meta">
                看到 {{ formatTime(c.position_sec) }} / {{ formatTime(c.duration_sec) }} · {{ formatRemain(c.position_sec, c.duration_sec) }}
              </div>
            </div>
          </div>
        </div>
      </section>

      <!-- Anime Channel (Merged: Online AnimeFlow + Local Animation) -->
      <section v-if="activeLib === 'anime'">
        <AnimeHubView
          :local-items="items"
          :external-query="animeSearchQuery"
          :open-subject-request="pendingAnimeSubjectId"
          :private-unlocked="unlocked"
          :current-user="currentUser"
          @open-local-item="openDetail"
          @progress-saved="loadAnimeContinue"
          @consumed-subject="pendingAnimeSubjectId = 0"
          @toast="showToast"
        />
      </section>

      <!-- Comics Shelf -->
      <section v-else-if="activeLib === 'comics'">
        <div class="section-header" style="flex-wrap:wrap">
          <div style="display:flex;align-items:baseline;gap:12px">
            <h2>{{ comicSectionTitle }}</h2>
            <span class="section-sub">
              共 {{ comicTotal }} 部<template v-if="comicTotalPages > 1"> · 第 {{ comicPage }} / {{ comicTotalPages }} 页</template> · 每小时自动扫描
            </span>
          </div>
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
            <button class="btn" :class="{ 'btn-primary': comicSort === 'rank' }" @click="setComicSort('rank')">
              按排行
            </button>
            <button class="btn" :class="{ 'btn-primary': comicSort === 'recent' }" @click="setComicSort('recent')">
              最近阅读
            </button>
            <button class="btn" :class="{ 'btn-primary': comicSort === 'title' }" @click="setComicSort('title')">
              按名称
            </button>
            <button v-if="unlocked && currentUser.is_admin" class="btn" @click="openComicOrderEditor">
              ⚙ 排序清单
            </button>
          </div>
        </div>

        <!-- Day / Year Mode Tabs + Period Pills -->
        <div v-if="unlocked || comicBuckets.total_count > 0" style="display:flex;flex-direction:column;gap:10px;margin-bottom:18px">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            <button class="nav-tab" :class="{ active: comicBucketType === 'day' }" @click="selectComicBucketType('day')">
              📅 日榜 ({{ comicBuckets.days.length }}天)
            </button>
            <button class="nav-tab" :class="{ active: comicBucketType === 'year' }" @click="selectComicBucketType('year')">
              🏆 年榜 ({{ comicBuckets.years.length }}年)
            </button>
            <button class="nav-tab" :class="{ active: comicBucketType === 'all' }" @click="selectComicBucketType('all')">
              📚 全部 ({{ comicBuckets.total_count }})
            </button>
          </div>

          <div
            v-if="comicBucketType === 'day' && comicBuckets.days.length"
            style="display:flex;align-items:center;gap:8px;overflow-x:auto;padding-bottom:4px"
          >
            <button
              v-for="d in comicBuckets.days"
              :key="d.key"
              class="btn"
              :class="{ 'btn-primary': comicBucketKey === d.key }"
              style="white-space:nowrap;flex-shrink:0"
              @click="selectComicBucketKey(d.key)"
            >
              {{ d.label }} ({{ d.count }})
            </button>
          </div>

          <div
            v-else-if="comicBucketType === 'year' && comicBuckets.years.length"
            style="display:flex;align-items:center;gap:8px;overflow-x:auto;padding-bottom:4px"
          >
            <button
              v-for="y in comicBuckets.years"
              :key="y.key"
              class="btn"
              :class="{ 'btn-primary': comicBucketKey === y.key }"
              style="white-space:nowrap;flex-shrink:0"
              @click="selectComicBucketKey(y.key)"
            >
              {{ y.label }} ({{ y.count }})
            </button>
          </div>
        </div>

        <div v-if="!comics.length" class="empty-state">
          暂无可见漫画。
        </div>
        <div v-else class="media-grid">
          <div v-for="c in comics" :key="c.id" class="media-card" @click="openComicCard(c)">
            <div class="poster-box">
              <img v-if="c.cover_url" :src="withPt(c.cover_url)" :alt="c.title" loading="lazy" />
              <div v-else class="poster-placeholder">{{ c.title }}</div>
              <span
                v-if="c.rank_order != null"
                class="pill-tl"
                style="background:var(--accent);color:#090b10;font-weight:800"
              >
                #{{ c.rank_order }}
              </span>
              <span :class="c.rank_order != null ? 'pill-tr' : 'pill-tl'">
                {{ c.is_collection ? `共 ${c.chapter_count} 话` : `${c.page_count} 页` }}
              </span>
              <div v-if="c.percent > 0" class="progress-bar">
                <div class="progress-bar-fill" :style="{ width: c.percent + '%' }"></div>
              </div>
            </div>
            <div class="card-body">
              <div class="card-title">{{ c.title }}</div>
              <div class="card-meta">
                <template v-if="c.is_collection">
                  {{
                    c.last_read_at > 0 && c.last_chapter_index >= 0
                      ? `读至第 ${c.last_chapter_index + 1} 话 · 第 ${c.page_index + 1} 页`
                      : `共 ${c.chapter_count} 话 · ${c.page_count} 页`
                  }}
                </template>
                <template v-else>
                  {{ c.last_read_at > 0 ? `读至第 ${c.page_index + 1} / ${c.page_count} 页` : `${c.page_count} 页 · 未读` }}
                </template>
              </div>
            </div>
          </div>
        </div>

        <!-- Comic Pagination Bar -->
        <div
          v-if="comicTotalPages > 1"
          style="display:flex;justify-content:center;align-items:center;gap:8px;flex-wrap:wrap;margin-top:26px;padding-bottom:12px"
        >
          <button class="btn" :disabled="comicPage <= 1" @click="goComicPage(comicPage - 1)">← 上一页</button>
          <template v-for="(p, idx) in comicPageNumbers" :key="`${p}-${idx}`">
            <span v-if="p === '...'" style="color:var(--muted);padding:0 4px">…</span>
            <button
              v-else
              class="btn"
              :class="{ 'btn-primary': p === comicPage }"
              style="min-width:38px"
              @click="goComicPage(p)"
            >
              {{ p }}
            </button>
          </template>
          <button class="btn" :disabled="comicPage >= comicTotalPages" @click="goComicPage(comicPage + 1)">下一页 →</button>
          <span class="section-sub" style="margin-left:6px">共 {{ comicTotal }} 部（每页 {{ comicPageSize }} 部）</span>
        </div>
      </section>

      <!-- Main Library Grid -->
      <section v-else>
        <div class="section-header">
          <h2>{{ currentSectionTitle }}</h2>
          <span class="section-sub">共 {{ items.length }} 项</span>
        </div>

        <div v-if="loading" class="empty-state">加载媒体库中...</div>
        <div v-else-if="!items.length" class="empty-state">
          暂无匹配的影片，可以点击右上角「扫描」刷新媒体目录。
        </div>
        <div v-else class="media-grid" :class="{ 'wide-mode': isWideGrid }">
          <div v-for="item in items" :key="item.id" class="media-card" @click="openDetail(item.id)">
            <div class="poster-box" :class="{ wide: isWideGrid }">
              <img v-if="item.cover_url" :src="withPt(item.cover_url)" :alt="item.title" loading="lazy" />
              <div v-else class="poster-placeholder">{{ item.title }}</div>
              <span class="pill-tl">
                {{ item.file_count > 1 ? `共 ${item.file_count} ${item.kind === 'series' ? '集' : '段'}` : item.library_label }}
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
                <span>{{ formatTime(item.total_duration) || item.library_label }}</span>
              </div>
            </div>
          </div>
        </div>
      </section>
    </main>

    <!-- Detail Modal -->
    <ItemDetailModal
      v-if="detailItem"
      :item="detailItem"
      @close="detailItem = null"
      @play="startPlay"
      @updated="onItemUpdated"
      @toast="showToast"
    />

    <!-- Fullscreen Player -->
    <VideoPlayerModal
      v-if="playerState"
      :item="playerState.item"
      :initial-file-id="playerState.fileId"
      @close="onPlayerClose"
      @progress-saved="loadContinue"
    />

    <!-- Comic Collection Chapters Modal -->
    <ComicChaptersModal
      v-if="chapterComic"
      ref="chaptersModalRef"
      :comic="chapterComic"
      @close="chapterComic = null"
      @select-chapter="onSelectComicChapter"
    />

    <!-- Fullscreen Comic Reader -->
    <ComicReaderModal
      v-if="activeComic"
      :comic="activeComic.comic"
      :chapter="activeComic.chapter"
      :chapters="activeComic.chapters"
      @close="onComicReaderClose"
      @progress-saved="onComicProgressSaved"
    />

    <!-- Comic Order Editor Modal -->
    <div v-if="comicOrderOpen" class="modal-mask" @click.self="comicOrderOpen = false">
      <div class="modal-panel" style="max-width:680px;padding:24px">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px">
          <h3 style="font-size:17px">漫画排行清单（order.txt）</h3>
          <button class="btn" @click="comicOrderOpen = false">✕</button>
        </div>
        <p style="font-size:12px;color:var(--muted);margin-bottom:12px;line-height:1.6">
          每行填一个压缩包文件名（带或不带 .zip 均可）或作品名，从第 1 行起依次记为 #1、#2、#3……也支持在目录中直接放 <code>ranking.json</code> 或给文件加 <code>001_</code> 编号前缀。
        </p>
        <textarea
          class="input"
          rows="13"
          v-model="comicOrderText"
          placeholder="例如：&#10;【たことかいと】きみの全てを奪うまで.zip"
          style="font-family:ui-monospace,monospace;font-size:12px;margin-bottom:14px"
        ></textarea>
        <div style="display:flex;justify-content:flex-end;gap:10px">
          <button class="btn" @click="comicOrderOpen = false">取消</button>
          <button class="btn btn-primary" :disabled="savingComicOrder" @click="saveComicOrder">
            {{ savingComicOrder ? '保存中...' : '保存并按此排行排序' }}
          </button>
        </div>
      </div>
    </div>

    <!-- PIN / Settings Modals -->
    <SettingsPinModals
      v-if="modalMode"
      :mode="modalMode"
      :scan-status="scanStatus"
      :current-user="currentUser"
      @close="modalMode = ''"
      @unlocked="onPrivateUnlocked"
      @scan="triggerScan"
      @libraries-changed="onLibrariesChanged"
      @toast="showToast"
    />

    <div v-if="toastMsg" class="toast">{{ toastMsg }}</div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { apiFetch, setAuthExpiredHandler, setPrivateToken, withPt } from './api'
import { formatRemain, formatResolution, formatTime } from './utils'
import LoginView from './components/LoginView.vue'
import AnimeHubView from './components/AnimeHubView.vue'
import ItemDetailModal from './components/ItemDetailModal.vue'
import VideoPlayerModal from './components/VideoPlayerModal.vue'
import ComicReaderModal from './components/ComicReaderModal.vue'
import ComicChaptersModal from './components/ComicChaptersModal.vue'
import SettingsPinModals from './components/SettingsPinModals.vue'

const authChecking = ref(true)
const currentUser = ref(null)

const libraries = ref([])
const comics = ref([])
const comicBuckets = ref({ days: [], years: [], other_count: 0, total_count: 0 })
const comicBucketType = ref('day')
const comicBucketKey = ref('')
const comicPage = ref(1)
const comicPageSize = 20
const comicTotal = ref(0)
const comicTotalPages = ref(1)
const chapterComic = ref(null)
const chaptersModalRef = ref(null)
const activeComic = ref(null)
const comicSort = ref('rank')
const comicOrderOpen = ref(false)
const comicOrderText = ref('')
const savingComicOrder = ref(false)
const unlocked = ref(false)
const activeLib = ref('anime')
const searchQuery = ref('')
const animeSearchQuery = ref('')
const searchReadonly = ref(true)
const pendingAnimeSubjectId = ref(0)
const sortBy = ref('recent')
const items = ref([])
const continueList = ref([])
const animeContinueList = ref([])
const loading = ref(true)
const scanStatus = ref({ running: false })

const detailItem = ref(null)
const playerState = ref(null)
const modalMode = ref('')
const toastMsg = ref('')

let searchTimer = null
let toastTimer = null
let scanPollTimer = null

const isWideGrid = computed(() => ['fc2', 'jaav'].includes(activeLib.value))
const comicsHasPrivateOnly = computed(
  () => comics.value.length > 0 && comics.value.every((c) => c.is_private)
)

const currentSectionTitle = computed(() => {
  if (searchQuery.value.trim()) return `搜索「${searchQuery.value.trim()}」`
  if (activeLib.value === 'all') return '全部影片'
  const lib = libraries.value.find((l) => l.key === activeLib.value)
  return lib ? lib.label : '媒体库'
})

const comicSectionTitle = computed(() => {
  if (searchQuery.value.trim()) return `漫画搜索「${searchQuery.value.trim()}」`
  if (comicBucketType.value === 'day' && comicBucketKey.value) return `日榜 · ${comicBucketKey.value}`
  if (comicBucketType.value === 'year' && comicBucketKey.value) {
    return `年榜 · ${/^\d+$/.test(comicBucketKey.value) ? comicBucketKey.value + '年' : comicBucketKey.value}`
  }
  return '全部漫画'
})

const comicPageNumbers = computed(() => {
  const total = comicTotalPages.value
  const cur = comicPage.value
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1)
  const out = [1]
  const start = Math.max(2, cur - 1)
  const end = Math.min(total - 1, cur + 1)
  if (start > 2) out.push('...')
  for (let i = start; i <= end; i++) out.push(i)
  if (end < total - 1) out.push('...')
  out.push(total)
  return out
})

function showToast(msg) {
  toastMsg.value = msg
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => {
    toastMsg.value = ''
  }, 2600)
}

function clearSearch() {
  searchQuery.value = ''
  animeSearchQuery.value = ''
  if (activeLib.value === 'comics') {
    comicPage.value = 1
    loadComics()
  } else {
    loadItems()
  }
}

async function onLoggedIn(user) {
  searchQuery.value = ''
  animeSearchQuery.value = ''
  searchReadonly.value = true
  currentUser.value = user
  setPrivateToken('')
  unlocked.value = false
  activeLib.value = 'anime'
  await refreshAll()
  try {
    const h = await apiFetch('/api/health')
    scanStatus.value = h.scan || { running: false }
    if (scanStatus.value.running) pollScanStatus()
  } catch {}
}

async function logout() {
  try {
    await apiFetch('/api/auth/logout', { method: 'POST', skipAuthRedirect: true })
  } catch {}
  setPrivateToken('')
  unlocked.value = false
  searchQuery.value = ''
  animeSearchQuery.value = ''
  currentUser.value = null
  detailItem.value = null
  playerState.value = null
  modalMode.value = ''
}

async function loadLibraries() {
  const res = await apiFetch('/api/libraries')
  unlocked.value = Boolean(res.unlocked)
  libraries.value = res.libraries || []
  if (!unlocked.value && ['fc2', 'jaav', 'private'].includes(activeLib.value)) {
    activeLib.value = 'all'
  }
}

async function loadComicBuckets() {
  try {
    const res = await apiFetch('/api/comics/buckets')
    comicBuckets.value = {
      days: res.days || [],
      years: res.years || [],
      other_count: res.other_count || 0,
      total_count: res.total_count || 0,
    }
    if (comicBucketType.value === 'day') {
      if (comicBuckets.value.days.length) {
        if (!comicBuckets.value.days.some((d) => d.key === comicBucketKey.value)) {
          comicBucketKey.value = comicBuckets.value.days[0].key
        }
      } else if (comicBuckets.value.years.length) {
        comicBucketType.value = 'year'
        comicBucketKey.value = comicBuckets.value.years[0].key
      } else {
        comicBucketKey.value = ''
      }
    } else if (comicBucketType.value === 'year') {
      if (comicBuckets.value.years.length) {
        if (!comicBuckets.value.years.some((y) => y.key === comicBucketKey.value)) {
          comicBucketKey.value = comicBuckets.value.years[0].key
        }
      } else if (comicBuckets.value.days.length) {
        comicBucketType.value = 'day'
        comicBucketKey.value = comicBuckets.value.days[0].key
      } else {
        comicBucketKey.value = ''
      }
    }
  } catch {
    comicBuckets.value = { days: [], years: [], other_count: 0, total_count: 0 }
  }
}

async function loadComics() {
  try {
    const params = new URLSearchParams({
      sort: comicSort.value,
      page: String(comicPage.value),
      page_size: String(comicPageSize),
    })
    const q = searchQuery.value.trim()
    if (q) {
      params.set('q', q)
      params.set('bucket_type', 'all')
    } else if (comicBucketType.value === 'day' || comicBucketType.value === 'year') {
      params.set('bucket_type', comicBucketType.value)
      if (comicBucketKey.value) params.set('bucket_key', comicBucketKey.value)
    } else {
      params.set('bucket_type', 'all')
    }
    const res = await apiFetch(`/api/comics?${params.toString()}`)
    comics.value = res.items || []
    comicTotal.value = Number(res.total ?? comics.value.length)
    comicTotalPages.value = Math.max(1, Number(res.total_pages ?? 1))
    comicPage.value = Math.min(Math.max(1, Number(res.page ?? comicPage.value)), comicTotalPages.value)
    if (!q && (comicBucketType.value === 'day' || comicBucketType.value === 'year') && res.bucket_key) {
      comicBucketKey.value = res.bucket_key
    }
  } catch {
    comics.value = []
    comicTotal.value = 0
    comicTotalPages.value = 1
  }
}

function goComicPage(nextPage) {
  const clamped = Math.min(Math.max(1, nextPage), comicTotalPages.value)
  if (clamped === comicPage.value) return
  comicPage.value = clamped
  loadComics().then(() => window.scrollTo({ top: 0, behavior: 'smooth' }))
}

function openComicCard(c) {
  if (c.is_collection) chapterComic.value = c
  else activeComic.value = { comic: c, chapter: null, chapters: [] }
}

function onSelectComicChapter(payload) {
  activeComic.value = payload
}

function onComicProgressSaved() {
  loadComics()
  chaptersModalRef.value?.reload?.()
}

function onComicReaderClose() {
  activeComic.value = null
  loadComics()
  chaptersModalRef.value?.reload?.()
}

function selectComicBucketType(nextType) {
  comicBucketType.value = nextType
  comicPage.value = 1
  if (nextType === 'day') comicBucketKey.value = comicBuckets.value.days[0]?.key || ''
  else if (nextType === 'year') comicBucketKey.value = comicBuckets.value.years[0]?.key || ''
  else comicBucketKey.value = ''
  loadComics()
}

function selectComicBucketKey(nextKey) {
  comicBucketKey.value = nextKey
  comicPage.value = 1
  loadComics()
}

function setComicSort(nextSort) {
  comicSort.value = nextSort
  comicPage.value = 1
  loadComics()
}

async function openComicOrderEditor() {
  comicOrderOpen.value = true
  try {
    const params = new URLSearchParams()
    if (comicBucketType.value === 'day' || comicBucketType.value === 'year') {
      params.set('bucket_type', comicBucketType.value)
      if (comicBucketKey.value) params.set('bucket_key', comicBucketKey.value)
    }
    const q = params.toString()
    const res = await apiFetch(`/api/comics/order${q ? '?' + q : ''}`)
    comicOrderText.value = res.content || ''
  } catch (e) {
    showToast(e.message)
  }
}

async function saveComicOrder() {
  savingComicOrder.value = true
  try {
    const payload = { content: comicOrderText.value }
    if (comicBucketType.value === 'day' || comicBucketType.value === 'year') {
      payload.bucket_type = comicBucketType.value
      payload.bucket_key = comicBucketKey.value
    }
    await apiFetch('/api/comics/order', { method: 'PUT', body: JSON.stringify(payload) })
    comicOrderOpen.value = false
    comicSort.value = 'rank'
    await loadComicBuckets()
    await loadComics()
    showToast('漫画排行清单已保存并生效')
  } catch (e) {
    showToast(e.message)
  } finally {
    savingComicOrder.value = false
  }
}

async function loadContinue() {
  try {
    const res = await apiFetch('/api/continue')
    continueList.value = res.items || []
  } catch {
    continueList.value = []
  }
}

async function loadAnimeContinue() {
  try {
    const res = await apiFetch('/api/anime/continue?limit=8')
    animeContinueList.value = res.items || []
  } catch {
    animeContinueList.value = []
  }
}

function openAnimeFromContinue(subjectId) {
  activeLib.value = 'anime'
  pendingAnimeSubjectId.value = subjectId
  loadItems()
}

async function loadItems() {
  loading.value = true
  try {
    const params = new URLSearchParams({
      library: activeLib.value === 'all' ? 'public' : activeLib.value,
      sort: sortBy.value,
    })
    if (searchQuery.value.trim()) {
      params.set('q', searchQuery.value.trim())
      if (unlocked.value && activeLib.value === 'all') {
        params.set('library', 'all')
      }
    }
    const res = await apiFetch(`/api/items?${params.toString()}`)
    items.value = res.items || []
  } catch (e) {
    showToast(e.message)
  } finally {
    loading.value = false
  }
}

function debouncedLoadItems() {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    if (activeLib.value === 'comics') {
      comicPage.value = 1
      loadComics()
    } else if (activeLib.value === 'anime') {
      animeSearchQuery.value = searchQuery.value
      loadItems()
    } else {
      loadItems()
    }
  }, 260)
}

async function refreshAll() {
  await loadLibraries()
  await loadComicBuckets()
  await Promise.all([loadContinue(), loadAnimeContinue(), loadItems(), loadComics()])
}

function selectLib(key) {
  activeLib.value = key
  if (key === 'comics') {
    loadComicBuckets().then(() => loadComics())
  } else {
    loadItems()
  }
}

function toggleSort() {
  sortBy.value = sortBy.value === 'recent' ? 'title' : 'recent'
  loadItems()
}

async function openDetail(itemId) {
  try {
    detailItem.value = await apiFetch(`/api/items/${itemId}`)
  } catch (e) {
    showToast(e.message)
  }
}

async function quickResume(c) {
  try {
    const item = await apiFetch(`/api/items/${c.item_id}`)
    playerState.value = { item, fileId: c.file_id }
  } catch (e) {
    showToast(e.message)
  }
}

async function removeProgress(fileId) {
  try {
    await apiFetch(`/api/progress/${fileId}`, { method: 'DELETE' })
    loadContinue()
    loadItems()
  } catch (e) {
    showToast(e.message)
  }
}

function startPlay(item, fileId) {
  playerState.value = { item, fileId: fileId || item.files[0]?.id }
}

function onPlayerClose() {
  const openId = detailItem.value?.id
  playerState.value = null
  loadContinue()
  loadItems()
  if (openId) openDetail(openId)
}

async function onItemUpdated(itemId) {
  await openDetail(itemId)
  await loadItems()
}

function onPrivateBtnClick() {
  if (unlocked.value) {
    setPrivateToken('')
    unlocked.value = false
    if (['fc2', 'jaav', 'private'].includes(activeLib.value)) {
      activeLib.value = 'all'
    }
    refreshAll()
    showToast('已重新锁定私密片库')
  } else {
    modalMode.value = 'pin'
  }
}

async function onLibrariesChanged() {
  await loadLibraries()
  if (activeLib.value !== 'anime' && activeLib.value !== 'comics') {
    await loadItems()
  }
}

async function onPrivateUnlocked() {
  showToast('私密片库已解锁')
  await refreshAll()
}

async function triggerScan() {
  try {
    const res = await apiFetch('/api/scan', { method: 'POST' })
    scanStatus.value = res.status || { running: true }
    showToast('开始增量扫描媒体库...')
    pollScanStatus()
  } catch (e) {
    showToast(e.message)
  }
}

function pollScanStatus() {
  clearInterval(scanPollTimer)
  scanPollTimer = setInterval(async () => {
    try {
      const st = await apiFetch('/api/scan/status')
      scanStatus.value = st
      if (!st.running) {
        clearInterval(scanPollTimer)
        await refreshAll()
        showToast(`扫描完成：${st.scanned_items} 部作品 / ${st.scanned_files} 个视频`)
      }
    } catch {
      clearInterval(scanPollTimer)
    }
  }, 1500)
}

onMounted(async () => {
  setAuthExpiredHandler(() => {
    currentUser.value = null
    setPrivateToken('')
    unlocked.value = false
  })
  try {
    const me = await apiFetch('/api/auth/me', { skipAuthRedirect: true })
    currentUser.value = me.user
  } catch {
    currentUser.value = null
  } finally {
    authChecking.value = false
  }
  if (currentUser.value) {
    searchReadonly.value = true
    await refreshAll()
    try {
      const h = await apiFetch('/api/health')
      scanStatus.value = h.scan || { running: false }
      if (scanStatus.value.running) pollScanStatus()
    } catch {}
  }
})
</script>
