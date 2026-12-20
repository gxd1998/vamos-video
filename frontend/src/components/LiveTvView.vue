<template>
  <div class="live-shell">
    <!-- Left Channel List -->
    <aside class="live-sidebar">
      <div class="live-side-top">
        <div class="live-groups">
          <button
            class="grp-btn"
            :class="{ active: activeGroup === 'all' }"
            @click="activeGroup = 'all'"
          >
            全部 ({{ channels.length }})
          </button>
          <button
            v-for="g in groups"
            :key="g"
            class="grp-btn"
            :class="{ active: activeGroup === g }"
            @click="activeGroup = g"
          >
            {{ g }}
          </button>
        </div>
        <button class="btn" style="width:100%;justify-content:center;margin-top:8px" @click="openM3uEditor">
          ⚙ 管理 / 更新直播源
        </button>
      </div>

      <div class="channel-list">
        <div
          v-for="ch in filteredChannels"
          :key="ch.id"
          class="channel-row"
          :class="{ active: activeChannel?.id === ch.id }"
          @click="selectChannel(ch, 0)"
        >
          <span class="ch-num">{{ String(ch.id).padStart(2, '0') }}</span>
          <img v-if="ch.logo" :src="ch.logo" class="ch-logo" @error="onLogoErr" />
          <div class="ch-info">
            <div class="ch-name">{{ ch.name }}</div>
            <div class="ch-sub">{{ ch.group }} · {{ ch.sources.length }} 条线路</div>
          </div>
          <span v-if="activeChannel?.id === ch.id" class="live-dot">●</span>
        </div>
        <div v-if="!filteredChannels.length" class="empty-state" style="padding:36px 12px">
          暂无频道，可点击上方按钮导入 M3U 直播源
        </div>
      </div>
    </aside>

    <!-- Right Live Stage -->
    <section class="live-stage">
      <div class="live-video-box">
        <video
          ref="videoEl"
          class="live-video"
          controls
          autoplay
          playsinline
          @playing="statusText = ''"
          @waiting="statusText = '缓冲中...'"
        />
        <div v-if="statusText" class="live-status-pill">{{ statusText }}</div>
      </div>

      <div v-if="activeChannel" class="live-bar">
        <div>
          <div class="live-cur-title">
            <span class="live-tag">LIVE</span>
            {{ activeChannel.name }}
          </div>
          <div class="live-cur-sub">
            当前线路 {{ activeSourceIdx + 1 }} / {{ activeChannel.sources.length }}
            <span v-if="failoverNote" style="color:var(--accent)"> · {{ failoverNote }}</span>
          </div>
        </div>

        <div class="live-controls">
          <button class="btn" @click="zapChannel(-1)">◀ 上一台</button>
          <button class="btn" @click="zapChannel(1)">下一台 ▶</button>
          <div class="line-pills">
            <button
              v-for="(_u, idx) in activeChannel.sources"
              :key="idx"
              class="btn"
              :class="{ 'btn-primary': activeSourceIdx === idx }"
              @click="selectChannel(activeChannel, idx)"
            >
              线路 {{ idx + 1 }}
            </button>
          </div>
        </div>
      </div>
    </section>

    <!-- M3U Editor Modal -->
    <div v-if="editorOpen" class="modal-mask" @click.self="editorOpen = false">
      <div class="modal-panel" style="max-width:720px;padding:24px">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px">
          <h3 style="font-size:17px">管理 M3U 直播源</h3>
          <button class="btn" @click="editorOpen = false">✕</button>
        </div>

        <div class="field">
          <label>方式一：从远程 M3U 订阅链接一键拉取</label>
          <div style="display:flex;gap:8px">
            <input class="input" v-model="importUrl" placeholder="https://.../live.m3u" />
            <button class="btn btn-primary" :disabled="saving" @click="importFromUrl">拉取</button>
          </div>
        </div>

        <div class="field">
          <label>方式二：直接编辑 / 粘贴 M3U 文本</label>
          <textarea
            class="input"
            rows="12"
            v-model="m3uText"
            style="font-family:ui-monospace,monospace;font-size:12px"
          ></textarea>
        </div>

        <div style="display:flex;justify-content:flex-end;gap:10px">
          <button class="btn" @click="editorOpen = false">取消</button>
          <button class="btn btn-primary" :disabled="saving" @click="saveM3u">
            {{ saving ? '保存中...' : '保存并刷新频道' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import Hls from 'hls.js'
import { apiFetch } from '../api'

const emit = defineEmits(['toast'])

const channels = ref([])
const groups = ref([])
const activeGroup = ref('all')
const activeChannel = ref(null)
const activeSourceIdx = ref(0)
const statusText = ref('')
const failoverNote = ref('')

const editorOpen = ref(false)
const m3uText = ref('')
const importUrl = ref('')
const saving = ref(false)

const videoEl = ref(null)
let hls = null

const filteredChannels = computed(() => {
  if (activeGroup.value === 'all') return channels.value
  return channels.value.filter((c) => c.group === activeGroup.value)
})

function onLogoErr(e) {
  e.target.style.display = 'none'
}

function destroyHls() {
  if (hls) {
    hls.destroy()
    hls = null
  }
}

function selectChannel(ch, sourceIdx = 0) {
  if (!ch || !ch.sources?.length) return
  activeChannel.value = ch
  activeSourceIdx.value = sourceIdx
  failoverNote.value = ''
  statusText.value = `正在连接 ${ch.name}（线路 ${sourceIdx + 1}）...`

  const rawUrl = ch.sources[sourceIdx]
  const proxied = `/api/live/proxy?url=${encodeURIComponent(rawUrl)}`
  const v = videoEl.value
  if (!v) return

  destroyHls()

  if (Hls.isSupported()) {
    hls = new Hls({
      enableWorker: true,
      lowLatencyMode: false,
      manifestLoadingTimeOut: 12000,
      fragLoadingTimeOut: 12000,
      maxBufferLength: 20,
    })
    hls.loadSource(proxied)
    hls.attachMedia(v)
    hls.on(Hls.Events.MANIFEST_PARSED, () => {
      v.play().catch(() => {})
    })
    hls.on(Hls.Events.ERROR, (_ev, data) => {
      if (data.fatal) {
        tryFailover(ch, sourceIdx)
      }
    })
  } else if (v.canPlayType('application/vnd.apple.mpegurl')) {
    v.src = proxied
    v.play().catch(() => {})
  } else {
    statusText.value = '当前浏览器不支持 HLS 直播播放'
  }
}

function tryFailover(ch, failedIdx) {
  if (activeChannel.value?.id !== ch.id) return
  const nextIdx = failedIdx + 1
  if (nextIdx < ch.sources.length) {
    failoverNote.value = `线路 ${failedIdx + 1} 无响应，已自动切至线路 ${nextIdx + 1}`
    selectChannel(ch, nextIdx)
  } else {
    destroyHls()
    statusText.value = '当前频道所有备用线路均无响应，请稍后重试或切其他台'
  }
}

function zapChannel(delta) {
  const list = filteredChannels.value
  if (!list.length) return
  const curIdx = list.findIndex((c) => c.id === activeChannel.value?.id)
  const next = list[(curIdx + delta + list.length) % list.length]
  selectChannel(next, 0)
}

async function loadChannels() {
  try {
    const res = await apiFetch('/api/live/channels')
    channels.value = res.channels || []
    groups.value = res.groups || []
    if (channels.value.length && !activeChannel.value) {
      selectChannel(channels.value[0], 0)
    }
  } catch (e) {
    emit('toast', e.message)
  }
}

async function openM3uEditor() {
  editorOpen.value = true
  try {
    const res = await apiFetch('/api/live/m3u')
    m3uText.value = res.content || ''
  } catch {
    m3uText.value = ''
  }
}

async function saveM3u() {
  saving.value = true
  try {
    const res = await apiFetch('/api/live/m3u', {
      method: 'PUT',
      body: JSON.stringify({ content: m3uText.value }),
    })
    emit('toast', `已更新 ${res.channel_count} 个频道（${res.source_count} 条线路）`)
    editorOpen.value = false
    activeChannel.value = null
    await loadChannels()
  } catch (e) {
    emit('toast', e.message)
  } finally {
    saving.value = false
  }
}

async function importFromUrl() {
  if (!importUrl.value.trim()) return
  saving.value = true
  try {
    const res = await apiFetch('/api/live/import-url', {
      method: 'POST',
      body: JSON.stringify({ url: importUrl.value.trim() }),
    })
    emit('toast', `拉取成功：${res.channel_count} 个频道（${res.source_count} 条线路）`)
    editorOpen.value = false
    activeChannel.value = null
    await loadChannels()
  } catch (e) {
    emit('toast', e.message)
  } finally {
    saving.value = false
  }
}

onMounted(loadChannels)
onBeforeUnmount(destroyHls)
</script>

<style scoped>
.live-shell {
  display: grid;
  grid-template-columns: 300px 1fr;
  gap: 20px;
  align-items: start;
}
.live-sidebar {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  max-height: 76vh;
}
.live-side-top {
  padding: 12px;
  border-bottom: 1px solid var(--border);
}
.live-groups {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.grp-btn {
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid var(--border);
  color: var(--muted);
  padding: 5px 11px;
  border-radius: 8px;
  font-size: 12px;
  cursor: pointer;
}
.grp-btn.active {
  background: var(--accent);
  color: #090b10;
  border-color: transparent;
  font-weight: 700;
}
.channel-list {
  overflow-y: auto;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.channel-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 10px;
  border-radius: 10px;
  cursor: pointer;
  border: 1px solid transparent;
  transition: 0.15s;
}
.channel-row:hover {
  background: rgba(255, 255, 255, 0.05);
}
.channel-row.active {
  background: rgba(229, 169, 60, 0.14);
  border-color: rgba(229, 169, 60, 0.45);
}
.ch-num {
  font-size: 12px;
  font-weight: 700;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  width: 22px;
}
.ch-logo {
  width: 34px;
  height: 22px;
  object-fit: contain;
  background: rgba(255, 255, 255, 0.08);
  border-radius: 4px;
  padding: 2px;
}
.ch-info {
  flex: 1;
  min-width: 0;
}
.ch-name {
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ch-sub {
  font-size: 11px;
  color: var(--muted);
}
.live-dot {
  color: #56c288;
  font-size: 11px;
}

.live-stage {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.live-video-box {
  position: relative;
  aspect-ratio: 16 / 9;
  background: #000;
  border-radius: 14px;
  overflow: hidden;
  border: 1px solid var(--border);
}
.live-video {
  width: 100%;
  height: 100%;
  background: #000;
}
.live-status-pill {
  position: absolute;
  top: 14px;
  left: 50%;
  transform: translateX(-50%);
  background: rgba(9, 11, 16, 0.85);
  border: 1px solid rgba(229, 169, 60, 0.45);
  color: var(--accent);
  padding: 6px 14px;
  border-radius: 999px;
  font-size: 12px;
}
.live-bar {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 14px 18px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.live-cur-title {
  font-size: 16px;
  font-weight: 700;
  display: flex;
  align-items: center;
  gap: 8px;
}
.live-tag {
  font-size: 10px;
  background: #e05d5d;
  color: #fff;
  padding: 2px 6px;
  border-radius: 4px;
  letter-spacing: 0.6px;
}
.live-cur-sub {
  font-size: 12px;
  color: var(--muted);
  margin-top: 3px;
}
.live-controls, .line-pills {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

@media (max-width: 900px) {
  .live-shell {
    grid-template-columns: 1fr;
  }
  .live-sidebar {
    order: 2;
    max-height: 45vh;
  }
}
</style>
