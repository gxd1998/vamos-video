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
      :src="videoSrc"
      playsinline
      autoplay
      crossorigin="anonymous"
      @loadedmetadata="onLoadedMetadata"
      @timeupdate="onTimeUpdate"
      @play="playing = true"
      @pause="onPause"
      @waiting="buffering = true"
      @playing="buffering = false"
      @ended="onEnded"
      @error="onVideoError"
      @click="togglePlay"
    >
      <track
        v-if="activeVttUrl"
        :key="activeVttUrl"
        kind="subtitles"
        label="字幕"
        srclang="zh"
        :src="activeVttUrl"
        default
      />
    </video>

    <div v-if="buffering && !errorMsg" class="center-spinner">
      <div class="spinner"></div>
      <span>{{ isDirect ? '加载中...' : '实时转码缓冲中...' }}</span>
    </div>

    <div v-if="errorMsg" class="center-spinner">
      <p style="color:#f5b4b4;margin-bottom:10px">{{ errorMsg }}</p>
      <button class="btn btn-primary" @click="reloadAt(currentAbsTime)">重试播放</button>
    </div>

    <div v-if="sleepNotice" class="sleep-pill">{{ sleepNotice }}</div>

    <!-- Top HUD -->
    <div class="hud-top" :class="{ hidden: !controlsVisible && playing }">
      <div class="hud-top-left">
        <button class="hud-btn" @click="closePlayer">← 返回</button>
        <div class="hud-title-wrap">
          <div class="hud-title">{{ item.title }}</div>
          <div class="hud-sub" v-if="item.files.length > 1">{{ currentFile.episode_title }}</div>
        </div>
      </div>
      <div class="hud-top-right">
        <span class="mode-badge" :class="modeClass">{{ modeLabel }}</span>
        <span class="mode-badge" v-if="resText">{{ resText }}</span>
      </div>
    </div>

    <!-- Bottom HUD -->
    <div class="hud-bottom" :class="{ hidden: !controlsVisible && playing }">
      <!-- Seekbar -->
      <div class="seek-row">
        <span class="time-txt">{{ formatTime(currentAbsTime) }}</span>
        <div
          class="seek-track"
          ref="seekTrackEl"
          @click="onSeekClick"
        >
          <div class="seek-fill" :style="{ width: progressPct + '%' }">
            <div class="seek-thumb"></div>
          </div>
        </div>
        <span class="time-txt">{{ formatTime(totalDuration) }}</span>
      </div>

      <!-- Buttons -->
      <div class="ctrl-row">
        <div class="ctrl-left">
          <button class="hud-btn primary" @click="togglePlay">{{ playing ? '❚❚ 暂停' : '▶ 播放' }}</button>
          <button class="hud-btn" @click="seekBy(-10)">-10s</button>
          <button class="hud-btn" @click="seekBy(10)">+10s</button>
          <button v-if="hasPrev" class="hud-btn" @click="switchEpisode(fileIdx - 1)">上一集</button>
          <button v-if="hasNext" class="hud-btn" @click="switchEpisode(fileIdx + 1)">下一集</button>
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

          <select class="hud-select" :value="sleepSelectVal" @change="onSleepChange" title="定时关闭">
            <option value="0">{{ sleepRemaining > 0 ? `定时：${formatTime(sleepRemaining)}` : '定时：关' }}</option>
            <option value="15">定时：15 分钟</option>
            <option value="30">定时：30 分钟</option>
            <option value="60">定时：1 小时</option>
            <option value="custom">定时：自定义...</option>
            <option v-if="sleepRemaining > 0" value="cancel">取消定时</option>
          </select>

          <select class="hud-select" :value="selectedQuality" @change="onQualityChange" title="清晰度">
            <option value="original">画质：原画</option>
            <option value="720p">画质：720P 省流</option>
            <option value="480p">画质：480P 极速</option>
            <option value="360p">画质：360P 流畅</option>
          </select>

          <select class="hud-select" :value="playbackRate" @change="onRateChange" title="倍速">
            <option v-for="r in [0.75, 1, 1.25, 1.5, 2]" :key="r" :value="r">{{ r }}x</option>
          </select>

          <select
            v-if="currentFile.audio_tracks && currentFile.audio_tracks.length > 1"
            class="hud-select"
            :value="selectedAudio === null ? '' : String(selectedAudio)"
            @change="onAudioChange"
            title="音轨"
          >
            <option value="">音轨：默认</option>
            <option v-for="a in currentFile.audio_tracks" :key="a.index" :value="String(a.index)">
              {{ a.label }}
            </option>
          </select>

          <select
            v-if="currentFile.subtitles && currentFile.subtitles.length > 0"
            class="hud-select"
            :value="selectedSubKey"
            @change="onSubChange"
            title="字幕"
          >
            <option value="">字幕：关闭</option>
            <option v-for="s in currentFile.subtitles" :key="s.key" :value="s.key">
              {{ s.label }}{{ !s.is_text ? ' · 烧录' : '' }}
            </option>
          </select>

          <button class="hud-btn" @click="toggleFullscreen">{{ isFs ? '退出全屏' : '⛶ 全屏' }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { apiFetch, getPrivateToken } from '../api'
import { formatResolution, formatTime } from '../utils'

const props = defineProps({
  item: { type: Object, required: true },
  initialFileId: { type: Number, required: true },
})
const emit = defineEmits(['close', 'progress-saved'])

const rootEl = ref(null)
const videoEl = ref(null)
const seekTrackEl = ref(null)

const currentFileId = ref(props.initialFileId)
const playing = ref(false)
const buffering = ref(true)
const errorMsg = ref('')
const controlsVisible = ref(true)
const isFs = ref(false)

const baseOffset = ref(0)
const rawTime = ref(0)
const volume = ref(1)
const muted = ref(false)
const playbackRate = ref(1)

const selectedAudio = ref(null)
const selectedSubKey = ref('')
const isWanHost = !/^(localhost|127\.|192\.168\.|10\.|100\.|172\.(1[6-9]|2\d|3[01])\.)/.test(window.location.hostname)
const selectedQuality = ref(isWanHost ? '720p' : 'original')
const streamNonce = ref(0)

const sleepRemaining = ref(0)
const sleepSelectVal = ref('0')
let sleepTimerId = null
let sleepBannerTimer = null
const sleepNotice = ref('')

let hideTimer = null
let lastSavedAt = 0
let pendingInitialSeek = 0

const fileIdx = computed(() => {
  const idx = props.item.files.findIndex((f) => f.id === currentFileId.value)
  return idx >= 0 ? idx : 0
})
const currentFile = computed(() => props.item.files[fileIdx.value])
const hasPrev = computed(() => fileIdx.value > 0)
const hasNext = computed(() => fileIdx.value < props.item.files.length - 1)

const selectedSubObj = computed(() =>
  (currentFile.value.subtitles || []).find((s) => s.key === selectedSubKey.value) || null
)

const burnSubIndex = computed(() => {
  const s = selectedSubObj.value
  return s && !s.is_text ? s.stream_index : null
})

const isDirect = computed(() => {
  return (
    selectedQuality.value === 'original' &&
    Boolean(currentFile.value.web_direct) &&
    selectedAudio.value === null &&
    burnSubIndex.value === null
  )
})

const modeLabel = computed(() => {
  if (selectedQuality.value !== 'original') return `GPU 转码 · ${selectedQuality.value.toUpperCase()}`
  if (isDirect.value) return '直连原画'
  if (currentFile.value.web_remux && selectedAudio.value === null && burnSubIndex.value === null) return '无损直通'
  return burnSubIndex.value !== null ? '字幕烧录转码' : 'GPU 实时转码'
})
const modeClass = computed(() => (isDirect.value ? 'direct' : 'transcode'))
const resText = computed(() => formatResolution(currentFile.value.width, currentFile.value.height))

const totalDuration = computed(() => {
  const d = Number(currentFile.value.duration || 0)
  if (d > 0) return d
  return Number(videoEl.value?.duration || 0)
})

const currentAbsTime = computed(() => {
  return isDirect.value ? rawTime.value : baseOffset.value + rawTime.value
})

const progressPct = computed(() => {
  if (!totalDuration.value) return 0
  return Math.min(100, Math.max(0, (currentAbsTime.value / totalDuration.value) * 100))
})

const videoSrc = computed(() => {
  const f = currentFile.value
  const pt = getPrivateToken()
  if (isDirect.value) {
    const q = pt ? `?pt=${encodeURIComponent(pt)}` : ''
    return `/api/stream/${f.id}${q}`
  }
  const params = new URLSearchParams()
  if (baseOffset.value > 0.5) params.set('start', baseOffset.value.toFixed(2))
  if (selectedAudio.value !== null) params.set('audio', String(selectedAudio.value))
  if (burnSubIndex.value !== null) params.set('burn_sub', String(burnSubIndex.value))
  if (selectedQuality.value !== 'original') params.set('quality', selectedQuality.value)
  if (pt) params.set('pt', pt)
  params.set('_n', String(streamNonce.value))
  return `/api/webstream/${f.id}?${params.toString()}`
})

const activeVttUrl = computed(() => {
  const s = selectedSubObj.value
  if (!s || !s.is_text || !s.vtt_url) return ''
  const pt = getPrivateToken()
  const base = `/api/subtitle/${currentFile.value.id}/${s.key}.vtt`
  const params = new URLSearchParams()
  if (!isDirect.value && baseOffset.value > 0.5) {
    params.set('offset', baseOffset.value.toFixed(2))
  }
  if (pt) params.set('pt', pt)
  const qs = params.toString()
  return qs ? `${base}?${qs}` : base
})

function initFileState() {
  const f = currentFile.value
  errorMsg.value = ''
  buffering.value = true
  rawTime.value = 0

  const prog = f.progress || {}
  const resumePos = !prog.completed && prog.position_sec > 5 ? prog.position_sec : 0

  selectedAudio.value = prog.audio_index ?? null

  // Default subtitle selection: saved preference > external zh > internal zh text
  let subKey = prog.subtitle_key || ''
  if (!subKey && f.subtitles && f.subtitles.length > 0) {
    const extZh = f.subtitles.find((s) => s.source === 'external' && s.language === 'zh')
    const intZhText = f.subtitles.find((s) => s.source === 'internal' && s.is_text && s.language === 'zh')
    const anyText = f.subtitles.find((s) => s.is_text)
    subKey = (extZh || intZhText || anyText)?.key || ''
  }
  selectedSubKey.value = subKey

  if (selectedQuality.value === 'original' && f.web_direct && selectedAudio.value === null && burnSubIndex.value === null) {
    baseOffset.value = 0
    pendingInitialSeek = resumePos
  } else {
    baseOffset.value = resumePos
    pendingInitialSeek = 0
  }
  streamNonce.value++
}

function reloadAt(targetSec) {
  const t = Math.max(0, Math.min(totalDuration.value || targetSec, targetSec))
  errorMsg.value = ''
  buffering.value = true
  if (isDirect.value && videoEl.value) {
    videoEl.value.currentTime = t
    rawTime.value = t
    videoEl.value.play().catch(() => {})
  } else {
    baseOffset.value = t
    rawTime.value = 0
    streamNonce.value++
  }
}

function onLoadedMetadata() {
  const v = videoEl.value
  if (!v) return
  v.playbackRate = playbackRate.value
  v.volume = volume.value
  v.muted = muted.value
  if (isDirect.value && pendingInitialSeek > 0) {
    v.currentTime = pendingInitialSeek
    rawTime.value = pendingInitialSeek
    pendingInitialSeek = 0
  }
  enableTextTrack()
  v.play().catch(() => {})
}

function enableTextTrack() {
  const v = videoEl.value
  if (!v || !v.textTracks) return
  setTimeout(() => {
    for (let i = 0; i < v.textTracks.length; i++) {
      v.textTracks[i].mode = activeVttUrl.value ? 'showing' : 'hidden'
    }
  }, 80)
}

watch(activeVttUrl, () => {
  enableTextTrack()
})

function onTimeUpdate() {
  const v = videoEl.value
  if (!v) return
  rawTime.value = v.currentTime || 0
  const now = Date.now()
  if (now - lastSavedAt > 5000 && currentAbsTime.value > 2) {
    saveProgress()
  }
}

function onPause() {
  playing.value = false
  saveProgress()
}

function onEnded() {
  playing.value = false
  saveProgress(true)
  if (hasNext.value) {
    switchEpisode(fileIdx.value + 1)
  }
}

function onVideoError() {
  buffering.value = false
  errorMsg.value = '视频流加载中断或浏览器不支持当前轨道，点击重试。'
}

async function saveProgress(forceComplete = false) {
  lastSavedAt = Date.now()
  const pos = forceComplete && totalDuration.value > 0 ? totalDuration.value : currentAbsTime.value
  if (pos < 1) return
  try {
    await apiFetch('/api/progress', {
      method: 'POST',
      body: JSON.stringify({
        file_id: currentFile.value.id,
        position_sec: pos,
        duration_sec: totalDuration.value,
        audio_index: selectedAudio.value,
        subtitle_key: selectedSubKey.value,
      }),
    })
    emit('progress-saved')
  } catch {
    // Ignore transient progress save errors
  }
}

function togglePlay() {
  const v = videoEl.value
  if (!v) return
  if (v.paused) {
    v.play().catch(() => {})
  } else {
    v.pause()
  }
  wakeControls()
}

function seekBy(delta) {
  reloadAt(currentAbsTime.value + delta)
  wakeControls()
}

function onSeekClick(e) {
  const rect = seekTrackEl.value.getBoundingClientRect()
  const ratio = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width))
  if (totalDuration.value > 0) {
    reloadAt(ratio * totalDuration.value)
  }
}

function onVolumeChange(e) {
  const v = Number(e.target.value)
  volume.value = v
  muted.value = v === 0
  if (videoEl.value) {
    videoEl.value.volume = v
    videoEl.value.muted = muted.value
  }
}

function toggleMute() {
  muted.value = !muted.value
  if (videoEl.value) videoEl.value.muted = muted.value
}

function onRateChange(e) {
  playbackRate.value = Number(e.target.value)
  if (videoEl.value) videoEl.value.playbackRate = playbackRate.value
}

function flashSleepNotice(text) {
  sleepNotice.value = text
  clearTimeout(sleepBannerTimer)
  sleepBannerTimer = setTimeout(() => {
    sleepNotice.value = ''
  }, 2600)
}

function startSleepTimer(minutes) {
  clearInterval(sleepTimerId)
  sleepTimerId = null
  if (!minutes || minutes <= 0) {
    sleepRemaining.value = 0
    sleepSelectVal.value = '0'
    flashSleepNotice('已取消定时关闭')
    return
  }
  sleepRemaining.value = Math.round(minutes * 60)
  sleepSelectVal.value = '0'
  flashSleepNotice(`已设定 ${minutes} 分钟后自动暂停播放`)
  sleepTimerId = setInterval(() => {
    if (sleepRemaining.value <= 1) {
      clearInterval(sleepTimerId)
      sleepTimerId = null
      sleepRemaining.value = 0
      if (videoEl.value && !videoEl.value.paused) {
        videoEl.value.pause()
      }
      saveProgress()
      controlsVisible.value = true
      flashSleepNotice('定时时间到，已自动暂停播放')
    } else {
      sleepRemaining.value -= 1
    }
  }, 1000)
}

function onSleepChange(e) {
  const val = e.target.value
  sleepSelectVal.value = '0'
  if (val === 'cancel' || val === '0') {
    startSleepTimer(0)
    return
  }
  if (val === 'custom') {
    const raw = window.prompt('请输入定时关闭分钟数（例如 45）：', '45')
    if (raw === null) return
    const mins = Number(raw.trim())
    if (!Number.isFinite(mins) || mins <= 0 || mins > 600) {
      flashSleepNotice('请输入 1~600 之间的有效分钟数')
      return
    }
    startSleepTimer(mins)
    return
  }
  startSleepTimer(Number(val))
}

function onQualityChange(e) {
  const pos = currentAbsTime.value
  selectedQuality.value = e.target.value
  if (isDirect.value) {
    baseOffset.value = 0
    pendingInitialSeek = pos
  } else {
    baseOffset.value = pos
    pendingInitialSeek = 0
  }
  rawTime.value = 0
  streamNonce.value++
}

function onAudioChange(e) {
  const val = e.target.value
  const pos = currentAbsTime.value
  selectedAudio.value = val === '' ? null : Number(val)
  baseOffset.value = pos
  rawTime.value = 0
  streamNonce.value++
  saveProgress()
}

function onSubChange(e) {
  const prevBurn = burnSubIndex.value
  const pos = currentAbsTime.value
  selectedSubKey.value = e.target.value
  if (prevBurn !== burnSubIndex.value) {
    baseOffset.value = pos
    rawTime.value = 0
    streamNonce.value++
  }
  saveProgress()
}

function switchEpisode(newIdx) {
  saveProgress()
  currentFileId.value = props.item.files[newIdx].id
  initFileState()
}

function toggleFullscreen() {
  if (!document.fullscreenElement) {
    rootEl.value?.requestFullscreen?.().catch(() => {})
  } else {
    document.exitFullscreen?.().catch(() => {})
  }
}

function onFsChange() {
  isFs.value = Boolean(document.fullscreenElement)
}

function wakeControls() {
  controlsVisible.value = true
  clearTimeout(hideTimer)
  hideTimer = setTimeout(() => {
    if (playing.value) controlsVisible.value = false
  }, 3200)
}

function onKeyDown(e) {
  if (e.key === 'Escape') {
    if (document.fullscreenElement) document.exitFullscreen()
    else closePlayer()
  } else if (e.key === ' ') {
    e.preventDefault()
    togglePlay()
  } else if (e.key === 'ArrowLeft') {
    e.preventDefault()
    seekBy(-10)
  } else if (e.key === 'ArrowRight') {
    e.preventDefault()
    seekBy(10)
  } else if (e.key === 'f' || e.key === 'F') {
    toggleFullscreen()
  }
}

function closePlayer() {
  saveProgress()
  if (document.fullscreenElement) {
    document.exitFullscreen().catch(() => {})
  }
  emit('close')
}

onMounted(() => {
  initFileState()
  wakeControls()
  document.addEventListener('keydown', onKeyDown)
  document.addEventListener('fullscreenchange', onFsChange)
})

onBeforeUnmount(() => {
  clearTimeout(hideTimer)
  clearInterval(sleepTimerId)
  clearTimeout(sleepBannerTimer)
  document.removeEventListener('keydown', onKeyDown)
  document.removeEventListener('fullscreenchange', onFsChange)
  saveProgress()
})
</script>

<style scoped>
.player-backdrop {
  position: fixed;
  inset: 0;
  z-index: 100;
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
.video-el::cue {
  background: rgba(0, 0, 0, 0.58);
  color: #fff;
  font-size: 1.08em;
  text-shadow: 0 2px 6px #000;
}
.center-spinner {
  position: absolute;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  color: #d1d5db;
  font-size: 13px;
  background: rgba(0, 0, 0, 0.65);
  padding: 18px 26px;
  border-radius: 14px;
}
.spinner {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  border: 3px solid rgba(255, 255, 255, 0.2);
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
  padding: 18px 24px;
  transition: opacity 0.25s;
}
.hud-top {
  top: 0;
  background: linear-gradient(180deg, rgba(0,0,0,0.82) 0%, transparent 100%);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.hud-bottom {
  bottom: 0;
  background: linear-gradient(0deg, rgba(0,0,0,0.88) 0%, transparent 100%);
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.hud-top.hidden, .hud-bottom.hidden {
  opacity: 0;
  pointer-events: none;
}

.hud-top-left, .hud-top-right, .ctrl-left, .ctrl-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.hud-title {
  font-size: 16px;
  font-weight: 700;
}
.hud-sub {
  font-size: 12px;
  color: #cbd5e1;
}
.mode-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 4px 9px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.14);
}
.mode-badge.direct {
  background: rgba(86, 194, 136, 0.18);
  color: #7ee787;
  border: 1px solid rgba(86, 194, 136, 0.35);
}
.mode-badge.transcode {
  background: rgba(229, 169, 60, 0.18);
  color: #f3be5a;
  border: 1px solid rgba(229, 169, 60, 0.35);
}

.seek-row {
  display: flex;
  align-items: center;
  gap: 12px;
}
.time-txt {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: #e5e7eb;
  min-width: 52px;
}
.seek-track {
  flex: 1;
  height: 18px;
  display: flex;
  align-items: center;
  cursor: pointer;
}
.seek-track::before {
  content: '';
  position: absolute;
}
.seek-fill {
  position: relative;
  height: 5px;
  background: var(--accent);
  border-radius: 99px;
  box-shadow: 0 0 0 9999px rgba(255, 255, 255, 0.22) inset;
}
/* Override track background cleanly */
.seek-track {
  position: relative;
}
.seek-track::after {
  content: '';
  position: absolute;
  left: 0;
  right: 0;
  height: 5px;
  background: rgba(255, 255, 255, 0.22);
  border-radius: 99px;
  z-index: 0;
}
.seek-fill {
  z-index: 1;
  box-shadow: none;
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
  box-shadow: 0 0 8px rgba(0, 0, 0, 0.6);
}

.ctrl-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.hud-btn, .hud-select {
  background: rgba(255, 255, 255, 0.12);
  border: 1px solid rgba(255, 255, 255, 0.14);
  color: #fff;
  padding: 6px 12px;
  border-radius: 8px;
  font-size: 13px;
  cursor: pointer;
  backdrop-filter: blur(6px);
}
.hud-btn:hover, .hud-select:hover {
  background: rgba(255, 255, 255, 0.22);
}
.hud-btn.primary {
  background: var(--accent);
  color: #090b10;
  border-color: transparent;
  font-weight: 700;
}
.hud-select option {
  background: #141822;
  color: #fff;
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
.sleep-pill {
  position: absolute;
  top: 72px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 20;
  background: rgba(15, 19, 28, 0.88);
  border: 1px solid rgba(229, 169, 60, 0.55);
  color: #f3be5a;
  padding: 8px 18px;
  border-radius: 999px;
  font-size: 13px;
  font-weight: 600;
  pointer-events: none;
}
</style>
