<template>
  <!-- PIN Unlock Modal -->
  <div v-if="mode === 'pin'" class="modal-mask" @click.self="$emit('close')">
    <div class="modal-panel narrow">
      <h3 style="font-size:18px;margin-bottom:6px">解锁私密片库</h3>
      <p style="font-size:12px;color:var(--muted);margin-bottom:16px">
        输入 PIN 码（默认 1234）解锁隐藏目录，关闭标签页或点击上锁即自动隐藏。
      </p>
      <div class="field">
        <input
          ref="pinInputEl"
          class="input"
          type="password"
          v-model="pin"
          placeholder="输入 PIN 码"
          style="text-align:center;letter-spacing:8px;font-size:20px"
          @keyup.enter="submitPin"
        />
      </div>
      <p v-if="err" style="color:#f5b4b4;font-size:12px;margin-bottom:12px">{{ err }}</p>
      <div style="display:flex;gap:10px">
        <button class="btn" style="flex:1;justify-content:center" @click="$emit('close')">取消</button>
        <button class="btn btn-primary" style="flex:1;justify-content:center" :disabled="busy" @click="submitPin">
          {{ busy ? '验证中...' : '解锁' }}
        </button>
      </div>
    </div>
  </div>

  <!-- Settings Modal -->
  <div v-else-if="mode === 'settings'" class="modal-mask" @click.self="$emit('close')">
    <div class="modal-panel narrow" style="max-width:480px">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:18px">
        <h3 style="font-size:18px">影院设置</h3>
        <button class="btn" @click="$emit('close')">✕</button>
      </div>

      <div class="setting-block">
        <h4>服务端状态</h4>
        <div class="kv"><span>媒体目录</span><code>{{ serverSettings.media_root }}</code></div>
        <div class="kv">
          <span>硬件转码引擎</span>
          <span :style="{ color: serverSettings.hw_accel !== 'software' ? '#7ee787' : '#fbbf24' }">
            {{
              serverSettings.hw_accel === 'nvenc'
                ? 'NVIDIA NVENC (GTX 1650)'
                : serverSettings.hw_accel === 'vaapi'
                ? 'Intel VAAPI 核显'
                : 'CPU 软件转码'
            }}
          </span>
        </div>
        <div class="kv">
          <span>媒体扫描</span>
          <button class="btn" :disabled="scanStatus.running" @click="$emit('scan')">
            {{ scanStatus.running ? '扫描中...' : '↻ 立即增量扫描' }}
          </button>
        </div>
      </div>

      <div class="setting-block">
        <h4>TMDB 中文刮削配置（可选）</h4>
        <p style="font-size:12px;color:var(--muted);margin-bottom:8px">
          当前状态：{{ serverSettings.has_tmdb_key ? '✅ 已配置 Key' : '未配置（仅使用本地封面与自动抽帧）' }}
        </p>
        <div style="display:flex;gap:8px">
          <input class="input" v-model="tmdbKey" placeholder="输入 TMDB API Key (v3)" />
          <button class="btn btn-primary" @click="saveTmdbKey">保存</button>
        </div>
      </div>

      <div class="setting-block">
        <h4>修改私密片库 PIN 码</h4>
        <div class="field">
          <input class="input" type="password" v-model="oldPin" placeholder="原 PIN 码（默认 1234）" />
        </div>
        <div class="field">
          <input class="input" type="password" v-model="newPin" placeholder="新 PIN 码（4~16 位）" />
        </div>
        <button class="btn btn-primary" @click="submitChangePin">更新 PIN 码</button>
      </div>

      <p v-if="msg" style="font-size:12px;color:var(--accent);margin-top:8px">{{ msg }}</p>
      <p v-if="err" style="font-size:12px;color:#f5b4b4;margin-top:8px">{{ err }}</p>
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { apiFetch, setPrivateToken } from '../api'

const props = defineProps({
  mode: { type: String, required: true }, // 'pin' | 'settings'
  scanStatus: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['close', 'unlocked', 'scan', 'toast'])

const pinInputEl = ref(null)
const pin = ref('')
const busy = ref(false)
const err = ref('')
const msg = ref('')

const serverSettings = ref({ has_tmdb_key: false, vaapi: false, media_root: '/data/jellyfin/media' })
const tmdbKey = ref('')
const oldPin = ref('')
const newPin = ref('')

async function submitPin() {
  if (!pin.value.trim()) return
  busy.value = true
  err.value = ''
  try {
    const res = await apiFetch('/api/private/unlock', {
      method: 'POST',
      body: JSON.stringify({ pin: pin.value.trim() }),
    })
    setPrivateToken(res.token)
    emit('unlocked')
    emit('close')
  } catch (e) {
    err.value = e.message
  } finally {
    busy.value = false
  }
}

async function saveTmdbKey() {
  err.value = ''
  msg.value = ''
  try {
    await apiFetch('/api/settings', {
      method: 'PUT',
      body: JSON.stringify({ tmdb_api_key: tmdbKey.value.trim() }),
    })
    serverSettings.value.has_tmdb_key = Boolean(tmdbKey.value.trim())
    tmdbKey.value = ''
    msg.value = 'TMDB API Key 已保存'
  } catch (e) {
    err.value = e.message
  }
}

async function submitChangePin() {
  err.value = ''
  msg.value = ''
  try {
    await apiFetch('/api/private/pin', {
      method: 'POST',
      body: JSON.stringify({ old_pin: oldPin.value, new_pin: newPin.value }),
    })
    oldPin.value = ''
    newPin.value = ''
    setPrivateToken('')
    msg.value = 'PIN 码已修改，旧会话已自动上锁'
    emit('toast', 'PIN 码已更新')
  } catch (e) {
    err.value = e.message
  }
}

onMounted(async () => {
  if (props.mode === 'pin') {
    setTimeout(() => pinInputEl.value?.focus(), 40)
  } else if (props.mode === 'settings') {
    try {
      serverSettings.value = await apiFetch('/api/settings')
    } catch {
      // ignore
    }
  }
})
</script>

<style scoped>
.setting-block {
  padding: 14px 0;
  border-top: 1px solid var(--border);
}
.setting-block h4 {
  font-size: 13px;
  color: var(--accent);
  margin-bottom: 10px;
}
.kv {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 13px;
  margin-bottom: 8px;
  color: #d1d5db;
}
.kv code {
  font-size: 12px;
  background: rgba(255,255,255,0.06);
  padding: 2px 7px;
  border-radius: 5px;
}
</style>
