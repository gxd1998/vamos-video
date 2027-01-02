<template>
  <!-- PIN Unlock Modal -->
  <div v-if="mode === 'pin'" class="modal-mask" @click.self="$emit('close')">
    <div class="modal-panel narrow">
      <h3 style="font-size:18px;margin-bottom:6px">解锁私密片库</h3>
      <p style="font-size:12px;color:var(--muted);margin-bottom:16px">
        输入 PIN 码解锁隐藏目录，关闭标签页或点击上锁即自动隐藏。
      </p>
      <form autocomplete="off" @submit.prevent="submitPin">
        <div class="field">
          <input
            ref="pinInputEl"
            class="input"
            type="password"
            name="private_pin_unlock"
            autocomplete="one-time-code"
            v-model="pin"
            placeholder="输入 PIN 码"
            style="text-align:center;letter-spacing:8px;font-size:20px"
          />
        </div>
        <p v-if="err" style="color:#f5b4b4;font-size:12px;margin-bottom:12px">{{ err }}</p>
        <div style="display:flex;gap:10px">
          <button type="button" class="btn" style="flex:1;justify-content:center" @click="$emit('close')">取消</button>
          <button type="submit" class="btn btn-primary" style="flex:1;justify-content:center" :disabled="busy">
            {{ busy ? '验证中...' : '解锁' }}
          </button>
        </div>
      </form>
    </div>
  </div>

  <!-- Settings Modal -->
  <div v-else-if="mode === 'settings'" class="modal-mask" @click.self="$emit('close')">
    <div class="modal-panel" style="max-width:740px;width:95vw;max-height:88vh;overflow-y:auto;padding:24px">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px">
        <h3 style="font-size:18px">影院设置</h3>
        <button class="btn" @click="$emit('close')">✕</button>
      </div>

      <!-- Tabs -->
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:16px">
        <button class="nav-tab" :class="{ active: tab === 'general' }" @click="tab = 'general'">常规与账号</button>
        <button v-if="currentUser?.is_admin" class="nav-tab" :class="{ active: tab === 'libraries' }" @click="openLibrariesTab">
          媒体目录 ({{ customLibs.length }})
        </button>
        <button v-if="currentUser?.is_admin" class="nav-tab" :class="{ active: tab === 'sources' }" @click="openSourcesTab">
          番剧源管理 ({{ animeSources.length }})
        </button>
        <button v-if="currentUser?.is_admin" class="nav-tab" :class="{ active: tab === 'users' }" @click="openUsersTab">
          成员管理 ({{ usersList.length }})
        </button>
      </div>

      <!-- Tab 1: General & Own Password -->
      <div v-if="tab === 'general'">
        <div class="setting-block">
          <h4>服务端状态</h4>
          <div class="kv"><span>当前账号</span><span>{{ currentUser?.display_name }} ({{ currentUser?.is_admin ? '管理员' : '成员' }})</span></div>
          <div class="kv"><span>媒体目录</span><code>{{ serverSettings.media_root }}</code></div>
          <div class="kv">
            <span>番剧缓存目录</span>
            <code>{{ serverSettings.anime_cache_dir || '/data/vamos-cinema/AnimeFlow' }}（上限 {{ serverSettings.anime_cache_max_gb || 100 }} GB）</code>
          </div>
          <div v-if="currentUser?.is_admin" class="kv">
            <span>边看边自动缓存</span>
            <label class="chk">
              <input
                type="checkbox"
                :checked="serverSettings.anime_auto_cache_on_watch !== false"
                @change="toggleAutoCacheOnWatch($event.target.checked)"
              />
              播放满 15 秒自动缓存，超 {{ serverSettings.anime_cache_max_gb || 100 }}G 自动清最早
            </label>
          </div>
          <div class="kv"><span>Clash 代理</span><code>{{ serverSettings.clash_proxy || '未配置' }}</code></div>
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
          <div v-if="currentUser?.is_admin" class="kv">
            <span>媒体扫描</span>
            <button class="btn" :disabled="scanStatus.running" @click="$emit('scan')">
              {{ scanStatus.running ? '扫描中...' : '↻ 立即增量扫描' }}
            </button>
          </div>
        </div>

        <form class="setting-block" autocomplete="off" @submit.prevent="submitChangePassword">
          <h4>修改登录密码</h4>
          <input
            type="text"
            autocomplete="username"
            :value="currentUser?.username || ''"
            readonly
            tabindex="-1"
            aria-hidden="true"
            style="position:absolute;left:-9999px;width:1px;height:1px;opacity:0;pointer-events:none"
          />
          <div class="field">
            <input class="input" type="password" name="old_login_pwd" autocomplete="new-password" v-model="oldPwd" placeholder="当前密码" />
          </div>
          <div class="field">
            <input class="input" type="password" name="new_login_pwd" autocomplete="new-password" v-model="newPwd" placeholder="新密码（6~64 位）" />
          </div>
          <button type="submit" class="btn btn-primary">更新登录密码</button>
        </form>

        <template v-if="currentUser?.is_admin">
          <form class="setting-block" autocomplete="off" @submit.prevent="saveTmdbKey">
            <h4>TMDB 中文刮削配置（可选）</h4>
            <p style="font-size:12px;color:var(--muted);margin-bottom:8px">
              当前状态：{{ serverSettings.has_tmdb_key ? '✅ 已配置 Key' : '未配置（仅使用本地封面与自动抽帧）' }}
            </p>
            <div style="display:flex;gap:8px">
              <input class="input" name="tmdb_api_key" autocomplete="off" v-model="tmdbKey" placeholder="输入 TMDB API Key (v3)" />
              <button type="submit" class="btn btn-primary">保存</button>
            </div>
          </form>

          <form class="setting-block" autocomplete="off" @submit.prevent="submitChangePin">
            <h4>修改私密片库 PIN 码</h4>
            <div class="field">
              <input class="input" type="password" name="old_private_pin" autocomplete="one-time-code" v-model="oldPin" placeholder="原 PIN 码（默认 1234）" />
            </div>
            <div class="field">
              <input class="input" type="password" name="new_private_pin" autocomplete="one-time-code" v-model="newPin" placeholder="新 PIN 码（4~16 位）" />
            </div>
            <button type="submit" class="btn btn-primary">更新 PIN 码</button>
          </form>
        </template>
      </div>

      <!-- Tab 1.5: Custom Media Directories (Admin) -->
      <div v-else-if="tab === 'libraries'">
        <form class="setting-block" autocomplete="off" style="border-top:none;padding-top:0" @submit.prevent="addCustomLibrary">
          <h4>添加自定义视频目录</h4>
          <p class="section-sub" style="margin-bottom:10px">
            可添加服务器任意绝对路径（如 <code>/data/movies2</code>、<code>/mnt/hdd/tv</code>），添加后自动扫描并在顶部导航栏和 App 端生效。
          </p>
          <div class="lib-create-grid">
            <input
              class="input"
              style="min-width:130px;flex:0.8"
              name="custom_lib_label"
              autocomplete="off"
              v-model="newLib.label"
              placeholder="分类名称（如 纪录片）"
            />
            <input
              class="input"
              style="min-width:220px;flex:1.6"
              name="custom_lib_path"
              autocomplete="off"
              v-model="newLib.root_path"
              placeholder="服务器绝对路径（如 /data/jellyfin/media/hanime）"
            />
            <button type="button" class="btn" @click="toggleDirBrowser">
              {{ dirBrowserOpen ? '收起浏览' : '📂 浏览目录' }}
            </button>
          </div>

          <div v-if="dirBrowserOpen" class="dir-browser-box">
            <div class="dir-browser-head">
              <span style="font-size:12px;color:#d1d5db">当前：<code>{{ browsePath }}</code></span>
              <div style="display:flex;gap:6px">
                <button v-if="browseParent" type="button" class="btn" style="padding:3px 8px;font-size:11px" @click="browseDir(browseParent)">
                  ↑ 上一级
                </button>
                <button type="button" class="btn btn-primary" style="padding:3px 8px;font-size:11px" @click="pickBrowsePath">
                  ✓ 选用此目录
                </button>
              </div>
            </div>
            <div v-if="browseErr" style="color:#f5b4b4;font-size:12px;margin-top:6px">{{ browseErr }}</div>
            <div v-else-if="!browseDirs.length" class="section-sub" style="margin-top:6px">该目录下没有子文件夹</div>
            <div v-else class="dir-chips">
              <button
                v-for="d in browseDirs"
                :key="d.path"
                type="button"
                class="dir-chip"
                @click="browseDir(d.path)"
              >
                📁 {{ d.name }}
              </button>
            </div>
          </div>

          <div style="display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin-top:10px">
            <select class="input" style="width:auto;min-width:130px" v-model="newLib.kind">
              <option value="movie">电影（单部影片）</option>
              <option value="series">剧集（多集连载）</option>
              <option value="clip">短片 / 番号（宽屏）</option>
            </select>
            <label class="chk">
              <input type="checkbox" v-model="newLib.is_private" />
              🔒 设为私密库（需 PIN 解锁可见）
            </label>
            <button type="submit" class="btn btn-primary" :disabled="savingLib">
              {{ savingLib ? '添加中...' : '+ 添加并扫描' }}
            </button>
          </div>
        </form>

        <div class="setting-block">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
            <h4 style="margin-bottom:0">已添加的自定义目录 ({{ customLibs.length }})</h4>
            <button class="btn" style="padding:4px 9px;font-size:12px" :disabled="scanStatus.running" @click="$emit('scan')">
              {{ scanStatus.running ? '扫描中...' : '↻ 立即扫描' }}
            </button>
          </div>
          <div v-if="!customLibs.length" class="empty-state" style="padding:20px 0">
            暂未添加自定义视频目录。
          </div>
          <div v-else class="table-list">
            <div v-for="lib in customLibs" :key="lib.id" class="item-row">
              <div style="min-width:190px;flex:1">
                <div style="font-size:13px;font-weight:600">
                  {{ lib.is_private ? '🔒 ' : '' }}{{ lib.label }}
                  <span class="mini-tag">{{ kindLabel(lib.kind) }}</span>
                  <span v-if="!lib.exists" class="mini-tag red">目录不存在</span>
                  <span v-else class="mini-tag">{{ lib.item_count }} 部 / {{ lib.file_count }} 文件</span>
                </div>
                <div class="section-sub" style="word-break:break-all;margin-top:2px">
                  <code>{{ lib.root_path }}</code>
                </div>
              </div>
              <div class="row-toggles">
                <select
                  class="input"
                  style="width:auto;padding:4px 8px;font-size:12px"
                  :value="lib.kind"
                  @change="updateCustomLibrary(lib, { kind: $event.target.value })"
                >
                  <option value="movie">电影</option>
                  <option value="series">剧集</option>
                  <option value="clip">短片</option>
                </select>
                <label class="chk">
                  <input type="checkbox" :checked="lib.enabled" @change="updateCustomLibrary(lib, { enabled: $event.target.checked })" />
                  启用
                </label>
                <label class="chk">
                  <input type="checkbox" :checked="lib.is_private" @change="updateCustomLibrary(lib, { is_private: $event.target.checked })" />
                  🔒 私密
                </label>
                <button class="btn" style="padding:4px 8px;font-size:11px" @click="renameCustomLibrary(lib)">改名</button>
                <button class="btn btn-danger-soft" style="padding:4px 8px;font-size:11px" @click="removeCustomLibrary(lib)">移除</button>
              </div>
            </div>
          </div>
        </div>

        <div class="setting-block">
          <h4>内置媒体目录（{{ serverSettings.media_root || '/data/jellyfin/media' }}）</h4>
          <div class="table-list">
            <div v-for="b in builtinLibs" :key="b.key" class="item-row" style="opacity:0.86">
              <div style="flex:1">
                <div style="font-size:13px;font-weight:600">
                  {{ b.is_private ? '🔒 ' : '' }}{{ b.label }}
                  <span class="mini-tag">{{ kindLabel(b.kind) }}</span>
                  <span class="mini-tag">{{ b.item_count }} 部 / {{ b.file_count }} 文件</span>
                </div>
                <div class="section-sub" style="margin-top:2px"><code>{{ b.root_path }}</code></div>
              </div>
              <span class="mini-tag gold">内置</span>
            </div>
          </div>
        </div>
      </div>

      <!-- Tab 2: AnimeFlow Sources Manager (Admin) -->
      <div v-else-if="tab === 'sources'">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:12px">
          <span class="section-sub">兼容 openAnimeFlow/animeFlow-assets 规则（API Level 1~4）</span>
          <div style="display:flex;gap:8px">
            <button class="btn" @click="showImportBox = !showImportBox">+ 手动导入 JSON</button>
            <button class="btn btn-primary" :disabled="syncingSources" @click="syncOfficialSources">
              {{ syncingSources ? '同步中...' : '↻ 同步 AnimeFlow 官方规则库' }}
            </button>
          </div>
        </div>

        <div v-if="showImportBox" class="import-box">
          <input class="input" style="margin-bottom:8px" v-model="importKey" placeholder="规则标识（可选，如 my_site）" />
          <textarea class="input" rows="6" v-model="importJson" placeholder="粘贴 AnimeFlow 插件 JSON 内容..."></textarea>
          <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:8px">
            <button class="btn" @click="showImportBox = false">取消</button>
            <button class="btn btn-primary" @click="importCustomSource">导入并启用</button>
          </div>
        </div>

        <div v-if="!animeSources.length" class="empty-state" style="padding:28px 0">
          尚未同步番剧源，请点击右上角「同步 AnimeFlow 官方规则库」。
        </div>
        <div v-else class="table-list">
          <div v-for="s in animeSources" :key="s.source_key" class="item-row">
            <div style="min-width:160px;flex:1">
              <div style="font-size:13px;font-weight:600">
                {{ s.name }}
                <span class="mini-tag">L{{ s.api_level }}</span>
                <span class="mini-tag">{{ s.source_key }}</span>
              </div>
              <div class="section-sub">v{{ s.version }} · 优先级 {{ s.priority }}</div>
            </div>
            <div class="row-toggles">
              <label class="chk">
                <input type="checkbox" :checked="s.enabled" @change="updateSourceFlag(s, 'enabled', $event.target.checked)" />
                启用
              </label>
              <label class="chk" title="抓取搜索/嗅探/代理流量走本机 Clash (127.0.0.1:7890)">
                <input type="checkbox" :checked="s.use_clash" @change="updateSourceFlag(s, 'use_clash', $event.target.checked)" />
                走 Clash
              </label>
              <label class="chk" title="强制经由服务器代理视频流（解决防盗链/CORS）">
                <input type="checkbox" :checked="s.force_proxy" @change="updateSourceFlag(s, 'force_proxy', $event.target.checked)" />
                强制代理
              </label>
              <label class="chk" title="勾选后仅在解锁私密片库时参与搜源与播放">
                <input type="checkbox" :checked="s.is_private" @change="updateSourceFlag(s, 'is_private', $event.target.checked)" />
                🔒 私密源
              </label>
              <button class="btn btn-danger-soft" style="padding:4px 8px;font-size:11px" @click="removeSource(s.source_key)">删</button>
            </div>
          </div>
        </div>
      </div>

      <!-- Tab 3: Multi-User Management (Admin) -->
      <div v-else-if="tab === 'users'">
        <form class="setting-block" autocomplete="off" style="border-top:none;padding-top:0" @submit.prevent="createMember">
          <h4>新增成员账号</h4>
          <div class="user-create-grid">
            <input class="input" name="new_member_user" autocomplete="off" v-model="newUser.username" placeholder="用户名（2~32位）" />
            <input class="input" name="new_member_nick" autocomplete="off" v-model="newUser.display_name" placeholder="昵称（可选）" />
            <input class="input" type="password" name="new_member_pwd" autocomplete="new-password" v-model="newUser.password" placeholder="初始密码（≥6位）" />
            <label class="chk">
              <input type="checkbox" v-model="newUser.can_access_private" />
              允许解锁私密库
            </label>
            <button type="submit" class="btn btn-primary">创建账号</button>
          </div>
        </form>

        <div class="setting-block">
          <h4>成员列表 ({{ usersList.length }})</h4>
          <div class="table-list">
            <div v-for="u in usersList" :key="u.id" class="item-row">
              <div>
                <div style="font-size:14px;font-weight:600">
                  {{ u.display_name }} <span class="section-sub">(@{{ u.username }})</span>
                  <span v-if="u.is_admin" class="mini-tag gold">管理员</span>
                  <span v-if="!u.is_active" class="mini-tag red">已停用</span>
                </div>
                <div class="section-sub">
                  私密库权限：{{ u.can_access_private ? '允许' : '禁止（隐藏）' }}
                </div>
              </div>
              <div class="row-toggles" v-if="!u.is_admin">
                <label class="chk">
                  <input type="checkbox" :checked="u.can_access_private" @change="toggleUserField(u, 'can_access_private', $event.target.checked)" />
                  私密库
                </label>
                <button class="btn" style="padding:4px 9px;font-size:12px" @click="resetUserPwd(u)">重置密码</button>
                <button class="btn" style="padding:4px 9px;font-size:12px" @click="toggleUserField(u, 'is_active', !u.is_active)">
                  {{ u.is_active ? '停用' : '启用' }}
                </button>
                <button class="btn btn-danger-soft" style="padding:4px 9px;font-size:12px" @click="deleteMember(u)">删除</button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <p v-if="msg" style="font-size:12px;color:var(--accent);margin-top:10px">{{ msg }}</p>
      <p v-if="err" style="font-size:12px;color:#f5b4b4;margin-top:10px">{{ err }}</p>
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { apiFetch, setPrivateToken } from '../api'

const props = defineProps({
  mode: { type: String, required: true }, // 'pin' | 'settings'
  scanStatus: { type: Object, default: () => ({}) },
  currentUser: { type: Object, default: null },
})
const emit = defineEmits(['close', 'unlocked', 'scan', 'toast', 'libraries-changed'])

const tab = ref('general')
const pinInputEl = ref(null)
const pin = ref('')
const busy = ref(false)
const err = ref('')
const msg = ref('')

const serverSettings = ref({ has_tmdb_key: false, vaapi: false, media_root: '/data/jellyfin/media' })
const tmdbKey = ref('')
const oldPin = ref('')
const newPin = ref('')
const oldPwd = ref('')
const newPwd = ref('')

// Custom Media Libraries
const builtinLibs = ref([])
const customLibs = ref([])
const savingLib = ref(false)
const newLib = ref({ label: '', root_path: '', kind: 'movie', is_private: false })
const dirBrowserOpen = ref(false)
const browsePath = ref('/data')
const browseParent = ref('')
const browseDirs = ref([])
const browseErr = ref('')

// Sources
const animeSources = ref([])
const syncingSources = ref(false)
const showImportBox = ref(false)
const importKey = ref('')
const importJson = ref('')

// Users
const usersList = ref([])
const newUser = ref({ username: '', display_name: '', password: '', can_access_private: false })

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

async function toggleAutoCacheOnWatch(val) {
  err.value = ''
  msg.value = ''
  try {
    await apiFetch('/api/settings', {
      method: 'PUT',
      body: JSON.stringify({ anime_auto_cache_on_watch: Boolean(val) }),
    })
    serverSettings.value.anime_auto_cache_on_watch = Boolean(val)
    msg.value = val ? '已开启边看边自动缓存' : '已关闭边看边自动缓存'
  } catch (e) {
    err.value = e.message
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

async function submitChangePassword() {
  err.value = ''
  msg.value = ''
  try {
    await apiFetch('/api/auth/password', {
      method: 'POST',
      body: JSON.stringify({ old_password: oldPwd.value, new_password: newPwd.value }),
    })
    oldPwd.value = ''
    newPwd.value = ''
    msg.value = '登录密码已更新'
    emit('toast', '登录密码已更新')
  } catch (e) {
    err.value = e.message
  }
}

function kindLabel(k) {
  return k === 'series' ? '剧集' : k === 'clip' ? '短片' : '电影'
}

async function loadLibrariesAdmin() {
  try {
    const res = await apiFetch('/api/admin/libraries')
    builtinLibs.value = res.builtins || []
    customLibs.value = res.customs || []
  } catch {}
}

function openLibrariesTab() {
  tab.value = 'libraries'
  err.value = ''
  msg.value = ''
  loadLibrariesAdmin()
}

async function browseDir(path) {
  browseErr.value = ''
  try {
    const res = await apiFetch(`/api/admin/fs/browse?path=${encodeURIComponent(path || '/data')}`)
    browsePath.value = res.path || path
    browseParent.value = res.parent || ''
    browseDirs.value = res.dirs || []
  } catch (e) {
    browseErr.value = e.message
    browseDirs.value = []
  }
}

function toggleDirBrowser() {
  dirBrowserOpen.value = !dirBrowserOpen.value
  if (dirBrowserOpen.value) {
    const seed = (newLib.value.root_path || '').trim() || serverSettings.value.media_root || '/data'
    browseDir(seed)
  }
}

function pickBrowsePath() {
  newLib.value.root_path = browsePath.value
  if (!newLib.value.label.trim()) {
    const seg = browsePath.value.split('/').filter(Boolean).pop() || ''
    if (seg) newLib.value.label = seg
  }
  dirBrowserOpen.value = false
}

async function addCustomLibrary() {
  err.value = ''
  msg.value = ''
  if (!newLib.value.label.trim() || !newLib.value.root_path.trim()) {
    err.value = '请填写分类名称和服务器绝对路径'
    return
  }
  savingLib.value = true
  try {
    await apiFetch('/api/admin/libraries', {
      method: 'POST',
      body: JSON.stringify({
        label: newLib.value.label.trim(),
        root_path: newLib.value.root_path.trim(),
        kind: newLib.value.kind,
        is_private: Boolean(newLib.value.is_private),
        enabled: true,
      }),
    })
    newLib.value = { label: '', root_path: '', kind: 'movie', is_private: false }
    dirBrowserOpen.value = false
    await loadLibrariesAdmin()
    emit('libraries-changed')
    msg.value = '目录已添加，后台正在增量扫描影片'
    emit('toast', '视频目录已添加并开始扫描')
  } catch (e) {
    err.value = e.message
  } finally {
    savingLib.value = false
  }
}

async function updateCustomLibrary(lib, patch) {
  err.value = ''
  msg.value = ''
  try {
    await apiFetch(`/api/admin/libraries/${lib.id}`, {
      method: 'PUT',
      body: JSON.stringify(patch),
    })
    await loadLibrariesAdmin()
    emit('libraries-changed')
    msg.value = `已更新目录「${lib.label}」`
  } catch (e) {
    err.value = e.message
  }
}

async function renameCustomLibrary(lib) {
  const next = window.prompt('输入新的分类名称（1~32 字）：', lib.label)
  if (!next || !next.trim() || next.trim() === lib.label) return
  await updateCustomLibrary(lib, { label: next.trim() })
}

async function removeCustomLibrary(lib) {
  if (!window.confirm(`确定从影院移除目录「${lib.label}」吗？（不会删除服务器磁盘上的任何视频文件）`)) return
  err.value = ''
  msg.value = ''
  try {
    await apiFetch(`/api/admin/libraries/${lib.id}`, { method: 'DELETE' })
    await loadLibrariesAdmin()
    emit('libraries-changed')
    msg.value = `已移除目录「${lib.label}」`
    emit('toast', `已移除目录「${lib.label}」`)
  } catch (e) {
    err.value = e.message
  }
}

async function loadSources() {
  try {
    const res = await apiFetch('/api/anime/sources')
    animeSources.value = res.sources || []
  } catch {}
}

function openSourcesTab() {
  tab.value = 'sources'
  loadSources()
}

async function syncOfficialSources() {
  syncingSources.value = true
  err.value = ''
  msg.value = ''
  try {
    const res = await apiFetch('/api/anime/sources/sync', { method: 'POST' })
    animeSources.value = res.sources || []
    msg.value = `已同步 ${res.synced} 个官方规则（共 ${res.total} 个）`
  } catch (e) {
    err.value = e.message
  } finally {
    syncingSources.value = false
  }
}

async function importCustomSource() {
  err.value = ''
  msg.value = ''
  try {
    await apiFetch('/api/anime/sources/import', {
      method: 'POST',
      body: JSON.stringify({ source_key: importKey.value.trim(), rule_json: importJson.value }),
    })
    importKey.value = ''
    importJson.value = ''
    showImportBox.value = false
    await loadSources()
    msg.value = '自定义规则导入成功并已启用'
  } catch (e) {
    err.value = e.message
  }
}

async function updateSourceFlag(src, field, val) {
  try {
    const res = await apiFetch(`/api/anime/sources/${encodeURIComponent(src.source_key)}`, {
      method: 'PUT',
      body: JSON.stringify({ [field]: val }),
    })
    Object.assign(src, res.source)
  } catch (e) {
    err.value = e.message
  }
}

async function removeSource(skey) {
  try {
    await apiFetch(`/api/anime/sources/${encodeURIComponent(skey)}`, { method: 'DELETE' })
    await loadSources()
  } catch (e) {
    err.value = e.message
  }
}

async function loadUsers() {
  try {
    const res = await apiFetch('/api/admin/users')
    usersList.value = res.users || []
  } catch {}
}

function openUsersTab() {
  tab.value = 'users'
  loadUsers()
}

async function createMember() {
  err.value = ''
  msg.value = ''
  try {
    await apiFetch('/api/admin/users', {
      method: 'POST',
      body: JSON.stringify(newUser.value),
    })
    newUser.value = { username: '', display_name: '', password: '', can_access_private: false }
    await loadUsers()
    msg.value = '新成员账号已创建'
  } catch (e) {
    err.value = e.message
  }
}

async function toggleUserField(u, field, val) {
  err.value = ''
  try {
    await apiFetch(`/api/admin/users/${u.id}`, {
      method: 'PUT',
      body: JSON.stringify({ [field]: val }),
    })
    await loadUsers()
  } catch (e) {
    err.value = e.message
  }
}

async function resetUserPwd(u) {
  const pwd = window.prompt(`为用户 ${u.username} 设置新密码（至少 6 位）：`)
  if (!pwd) return
  err.value = ''
  msg.value = ''
  try {
    await apiFetch(`/api/admin/users/${u.id}`, {
      method: 'PUT',
      body: JSON.stringify({ password: pwd }),
    })
    msg.value = `已重置 ${u.username} 的密码`
  } catch (e) {
    err.value = e.message
  }
}

async function deleteMember(u) {
  if (!window.confirm(`确定删除成员「${u.display_name} (@${u.username})」吗？`)) return
  err.value = ''
  try {
    await apiFetch(`/api/admin/users/${u.id}`, { method: 'DELETE' })
    await loadUsers()
    msg.value = `已删除成员 ${u.username}`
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
    } catch {}
    if (props.currentUser?.is_admin) {
      loadLibrariesAdmin()
      loadSources()
      loadUsers()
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
  gap: 10px;
}
.kv code {
  font-size: 12px;
  background: rgba(255,255,255,0.06);
  padding: 2px 7px;
  border-radius: 5px;
}
.import-box {
  background: rgba(255,255,255,0.03);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px;
  margin-bottom: 12px;
}
.table-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.item-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  background: rgba(255,255,255,0.03);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 10px 12px;
}
.row-toggles {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.chk {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: #d1d5db;
  cursor: pointer;
}
.mini-tag {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 99px;
  background: rgba(255,255,255,0.08);
  color: var(--muted);
  margin-left: 5px;
}
.mini-tag.gold {
  background: rgba(229,169,60,0.2);
  color: var(--accent);
}
.mini-tag.red {
  background: rgba(224,93,93,0.2);
  color: #fca5a5;
}
.user-create-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.user-create-grid .input {
  flex: 1;
  min-width: 140px;
}
.lib-create-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.dir-browser-box {
  margin-top: 10px;
  background: rgba(255, 255, 255, 0.03);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 10px 12px;
}
.dir-browser-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.dir-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
  max-height: 180px;
  overflow-y: auto;
}
.dir-chip {
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid var(--border);
  color: #e5e7eb;
  border-radius: 8px;
  padding: 4px 9px;
  font-size: 12px;
  cursor: pointer;
}
.dir-chip:hover {
  border-color: var(--accent);
  color: var(--accent);
}
</style>
