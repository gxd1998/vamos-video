<template>
  <div class="comic-backdrop" @click="onStageClick">
    <!-- Scroll (Webtoon) Mode -->
    <div
      v-if="readMode === 'scroll'"
      ref="scrollBox"
      class="comic-scroll-wrap"
      @scroll.passive="onScrollTrack"
    >
      <div class="comic-scroll-inner">
        <div
          v-for="idx in pageIndices"
          :key="idx"
          :id="'comic-pg-' + idx"
          :data-page-idx="idx"
          class="comic-page-slot"
        >
          <img
            v-if="shouldLoadScrollImg(idx)"
            :src="pageUrl(idx)"
            class="comic-img-scroll"
            loading="lazy"
            decoding="async"
            :alt="`第 ${idx + 1} 页`"
          />
          <div v-else class="comic-placeholder">第 {{ idx + 1 }} 页</div>
        </div>
      </div>
    </div>

    <!-- Paged Mode -->
    <div v-else class="comic-paged-wrap" @click.stop="onPagedClick">
      <img
        :key="currentPage"
        :src="pageUrl(currentPage)"
        class="comic-img-paged"
        decoding="async"
        :alt="`第 ${currentPage + 1} 页`"
      />
      <!-- Hidden prefetch for next 2 pages -->
      <img v-if="currentPage + 1 < comic.page_count" :src="pageUrl(currentPage + 1)" style="display:none" />
      <img v-if="currentPage + 2 < comic.page_count" :src="pageUrl(currentPage + 2)" style="display:none" />
    </div>

    <!-- Top HUD -->
    <div class="comic-hud top" :class="{ hidden: !hudVisible }" @click.stop>
      <div class="hud-left">
        <button class="hud-btn" @click="closeReader">← 返回</button>
        <div class="hud-title">{{ comic.title }}</div>
      </div>
      <div class="hud-right">
        <button class="hud-btn" @click="toggleMode">
          {{ readMode === 'scroll' ? '切换翻页' : '切换条漫' }}
        </button>
        <button class="hud-btn" @click="toggleQuality">
          {{ compressWidth > 0 ? '省流 WebP' : '原图' }}
        </button>
      </div>
    </div>

    <!-- Bottom HUD -->
    <div class="comic-hud bottom" :class="{ hidden: !hudVisible }" @click.stop>
      <button class="hud-btn" :disabled="currentPage <= 0" @click="jumpTo(currentPage - 1)">上一页</button>
      <input
        type="range"
        class="page-slider"
        :min="0"
        :max="Math.max(0, comic.page_count - 1)"
        :value="currentPage"
        @input="onSliderInput"
      />
      <span class="page-counter">{{ currentPage + 1 }} / {{ comic.page_count }}</span>
      <button
        class="hud-btn"
        :disabled="currentPage >= comic.page_count - 1"
        @click="jumpTo(currentPage + 1)"
      >
        下一页
      </button>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { apiFetch, getPrivateToken } from '../api'

const props = defineProps({
  comic: { type: Object, required: true },
})
const emit = defineEmits(['close', 'progress-saved'])

const isWanHost = !/^(localhost|127\.|192\.168\.|10\.|100\.|172\.(1[6-9]|2\d|3[01])\.)/.test(window.location.hostname)

const readMode = ref(localStorage.getItem('vamos_comic_mode') || 'scroll')
const compressWidth = ref(isWanHost ? 1200 : 0)
const currentPage = ref(Math.max(0, Math.min(props.comic.page_count - 1, props.comic.page_index || 0)))
const hudVisible = ref(true)
const scrollBox = ref(null)

let saveTimer = null
let scrollRaf = 0

const pageIndices = computed(() => Array.from({ length: props.comic.page_count || 0 }, (_, i) => i))

// Keep a generous 20-page rendered window around currentPage so even 774-page ZIPs use tiny RAM
function shouldLoadScrollImg(idx) {
  return Math.abs(idx - currentPage.value) <= 10
}

function pageUrl(idx) {
  const pt = getPrivateToken()
  const params = new URLSearchParams()
  if (compressWidth.value > 0) params.set('w', String(compressWidth.value))
  if (pt) params.set('pt', pt)
  const qs = params.toString()
  return `/api/comics/${props.comic.id}/page/${idx}${qs ? '?' + qs : ''}`
}

function scheduleSave() {
  clearTimeout(saveTimer)
  saveTimer = setTimeout(() => {
    apiFetch(`/api/comics/${props.comic.id}/progress`, {
      method: 'POST',
      body: JSON.stringify({ page_index: currentPage.value }),
    })
      .then(() => emit('progress-saved'))
      .catch(() => {})
  }, 600)
}

function jumpTo(idx) {
  const clamped = Math.max(0, Math.min((props.comic.page_count || 1) - 1, idx))
  currentPage.value = clamped
  scheduleSave()
  if (readMode.value === 'scroll') {
    nextTick(() => {
      const el = document.getElementById('comic-pg-' + clamped)
      el?.scrollIntoView({ behavior: 'instant', block: 'start' })
    })
  }
}

function onSliderInput(e) {
  jumpTo(Number(e.target.value))
}

function onScrollTrack() {
  if (scrollRaf) return
  scrollRaf = requestAnimationFrame(() => {
    scrollRaf = 0
    const box = scrollBox.value
    if (!box) return
    const midY = box.getBoundingClientRect().top + box.clientHeight * 0.35
    const slots = box.querySelectorAll('.comic-page-slot')
    let best = currentPage.value
    let bestDist = Infinity
    for (const el of slots) {
      const r = el.getBoundingClientRect()
      if (r.bottom >= midY && r.top <= midY) {
        best = Number(el.dataset.pageIdx)
        break
      }
      const d = Math.abs(r.top - midY)
      if (d < bestDist) {
        bestDist = d
        best = Number(el.dataset.pageIdx)
      }
    }
    if (best !== currentPage.value) {
      currentPage.value = best
      scheduleSave()
    }
  })
}

function onStageClick() {
  hudVisible.value = !hudVisible.value
}

function onPagedClick(e) {
  const ratio = e.clientX / Math.max(1, window.innerWidth)
  if (ratio < 0.32) {
    jumpTo(currentPage.value - 1)
  } else if (ratio > 0.68) {
    jumpTo(currentPage.value + 1)
  } else {
    hudVisible.value = !hudVisible.value
  }
}

function toggleMode() {
  readMode.value = readMode.value === 'scroll' ? 'paged' : 'scroll'
  localStorage.setItem('vamos_comic_mode', readMode.value)
  if (readMode.value === 'scroll') {
    nextTick(() => jumpTo(currentPage.value))
  }
}

function toggleQuality() {
  compressWidth.value = compressWidth.value > 0 ? 0 : 1200
}

function onKeyDown(e) {
  if (e.key === 'Escape') closeReader()
  else if (readMode.value === 'paged') {
    if (e.key === 'ArrowLeft') jumpTo(currentPage.value - 1)
    else if (e.key === 'ArrowRight' || e.key === ' ') {
      e.preventDefault()
      jumpTo(currentPage.value + 1)
    }
  }
}

function closeReader() {
  clearTimeout(saveTimer)
  apiFetch(`/api/comics/${props.comic.id}/progress`, {
    method: 'POST',
    body: JSON.stringify({ page_index: currentPage.value }),
  })
    .then(() => emit('progress-saved'))
    .catch(() => {})
  emit('close')
}

onMounted(() => {
  document.addEventListener('keydown', onKeyDown)
  if (readMode.value === 'scroll' && currentPage.value > 0) {
    nextTick(() => jumpTo(currentPage.value))
  }
})

onBeforeUnmount(() => {
  clearTimeout(saveTimer)
  cancelAnimationFrame(scrollRaf)
  document.removeEventListener('keydown', onKeyDown)
})
</script>

<style scoped>
.comic-backdrop {
  position: fixed;
  inset: 0;
  z-index: 100;
  background: #050608;
  user-select: none;
}
.comic-scroll-wrap {
  width: 100%;
  height: 100%;
  overflow-y: auto;
  padding: 58px 0 64px;
}
.comic-scroll-inner {
  max-width: 900px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  align-items: center;
}
.comic-page-slot {
  width: 100%;
  min-height: 460px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #0b0d12;
}
.comic-img-scroll {
  width: 100%;
  height: auto;
  display: block;
}
.comic-placeholder {
  color: #556075;
  font-size: 13px;
}
.comic-paged-wrap {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}
.comic-img-paged {
  max-width: 100%;
  max-height: 100%;
  object-fit: contain;
}
.comic-hud {
  position: fixed;
  left: 0;
  right: 0;
  padding: 12px 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background: rgba(9, 11, 16, 0.88);
  backdrop-filter: blur(10px);
  transition: opacity 0.2s, transform 0.2s;
}
.comic-hud.top {
  top: 0;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}
.comic-hud.bottom {
  bottom: 0;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
}
.comic-hud.hidden {
  opacity: 0;
  pointer-events: none;
}
.hud-left, .hud-right {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.hud-title {
  font-size: 14px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.hud-btn {
  background: rgba(255, 255, 255, 0.1);
  border: 1px solid rgba(255, 255, 255, 0.14);
  color: #fff;
  padding: 6px 12px;
  border-radius: 8px;
  font-size: 12px;
  cursor: pointer;
  white-space: nowrap;
}
.hud-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.page-slider {
  flex: 1;
  accent-color: var(--accent);
}
.page-counter {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--accent);
  min-width: 72px;
  text-align: center;
}
</style>
