<template>
  <div class="login-shell">
    <div class="login-card">
      <div class="login-brand">
        <div class="brand-icon" style="width:44px;height:44px;font-size:22px;border-radius:12px">影</div>
        <div>
          <h1>方隅影院</h1>
          <p>家庭私有影视 · 在线追番 · 多端进度同步</p>
        </div>
      </div>

      <form @submit.prevent="submitLogin" class="login-form">
        <div class="field">
          <label>用户名</label>
          <input
            ref="userInputEl"
            class="input"
            v-model="username"
            autocomplete="username"
            placeholder="请输入账号"
            required
          />
        </div>
        <div class="field">
          <label>密码</label>
          <input
            class="input"
            type="password"
            v-model="password"
            autocomplete="current-password"
            placeholder="请输入密码"
            required
          />
        </div>

        <p v-if="err" class="login-err">{{ err }}</p>

        <button class="btn btn-primary login-btn" type="submit" :disabled="busy">
          {{ busy ? '登录中...' : '登录进入' }}
        </button>
      </form>
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { apiFetch } from '../api'

const emit = defineEmits(['logged-in'])

const userInputEl = ref(null)
const username = ref('')
const password = ref('')
const busy = ref(false)
const err = ref('')

async function submitLogin() {
  if (!username.value.trim() || !password.value) return
  busy.value = true
  err.value = ''
  try {
    const res = await apiFetch('/api/auth/login', {
      method: 'POST',
      skipAuthRedirect: true,
      body: JSON.stringify({
        username: username.value.trim(),
        password: password.value,
      }),
    })
    emit('logged-in', res.user)
  } catch (e) {
    err.value = e.message || '登录失败'
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  setTimeout(() => userInputEl.value?.focus(), 40)
})
</script>

<style scoped>
.login-shell {
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: 24px;
  background: radial-gradient(circle at 30% 20%, rgba(229, 169, 60, 0.12), transparent 50%), var(--bg);
}
.login-card {
  width: 100%;
  max-width: 390px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 18px;
  padding: 30px 28px;
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.55);
}
.login-brand {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 24px;
}
.login-brand h1 {
  font-size: 20px;
  font-weight: 800;
  margin-bottom: 3px;
}
.login-brand p {
  font-size: 12px;
  color: var(--muted);
}
.login-form .field {
  margin-bottom: 14px;
}
.login-form label {
  display: block;
  font-size: 12px;
  color: var(--muted);
  margin-bottom: 6px;
}
.login-err {
  color: #f5b4b4;
  font-size: 12px;
  margin-bottom: 12px;
}
.login-btn {
  width: 100%;
  justify-content: center;
  padding: 10px 16px;
  font-size: 14px;
  margin-top: 6px;
}
</style>
