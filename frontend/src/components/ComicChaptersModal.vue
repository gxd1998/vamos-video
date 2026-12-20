<template>
  <div class="modal-mask" @click.self="$emit('close')">
    <div class="modal-panel chap-modal">
      <div class="chap-header">
        <div class="chap-cover-wrap">
          <img v-if="comic.cover_url" :src="withPt(comic.cover_url)" :alt="comic.title" />
          <div v-else class="chap-cover-ph">{{ comic.title }}</div>
        </div>
        <div class="chap-info">
          <div class="chap-title-row">
            <span v-if="comic.rank_order != null" class="rank-chip">#{{ comic.rank_order }}</span>
            <h3>{{ comic.title }}</h3>
          </div>
          <div class="chap-meta">
            共 {{ chapters.length || comic.chapter_count }} 话 · {{ comic.page_count }} 页
          </div>
          <div class="chap-actions">
            <button v-if="resumeChapter" class="btn btn-primary" @click="openChapter(resumeChapter)">
              ▶ {{ resumeChapter.last_read_at > 0 ? `继续：第 ${resumeChapter.chapter_index + 1} 话` : '从第 1 话开始' }}
            </button>
            <button class="btn" @click="reversed = !reversed">
              {{ reversed ? '↓ 倒序' : '↑ 正序' }}
            </button>
            <button class="btn" @click="$emit('close')">✕ 关闭</button>
          </div>
        </div>
      </div>

      <div v-if="loading" class="empty-state" style="padding:36px 0">加载章节列表中...</div>
      <div v-else-if="!chapters.length" class="empty-state" style="padding:36px 0">暂无可读取章节</div>
      <div v-else class="chap-list">
        <div
          v-for="ch in displayChapters"
          :key="ch.id"
          class="chap-item"
          :class="{ active: ch.id === resumeChapterId && ch.last_read_at > 0 }"
          @click="openChapter(ch)"
        >
          <div class="chap-thumb">
            <img v-if="ch.cover_url" :src="withPt(ch.cover_url)" :alt="ch.title" loading="lazy" />
            <span v-else>{{ ch.chapter_index + 1 }}</span>
          </div>
          <div class="chap-body">
            <div class="chap-item-title">
              <span class="chap-idx">#{{ ch.chapter_index + 1 }}</span>
              {{ ch.title }}
            </div>
            <div class="chap-item-meta">
              {{
                ch.last_read_at > 0
                  ? `读至第 ${ch.page_index + 1} / ${ch.page_count} 页（${ch.percent}%）`
                  : `${ch.page_count} 页 · 未读`
              }}
            </div>
            <div v-if="ch.percent > 0" class="chap-prog">
              <div class="chap-prog-fill" :style="{ width: ch.percent + '%' }"></div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { apiFetch, withPt } from '../api'

const props = defineProps({
  comic: { type: Object, required: true },
})
const emit = defineEmits(['close', 'select-chapter'])

const loading = ref(true)
const chapters = ref([])
const resumeChapterId = ref(0)
const reversed = ref(false)

const displayChapters = computed(() =>
  reversed.value ? [...chapters.value].reverse() : chapters.value
)

const resumeChapter = computed(() => {
  if (!chapters.value.length) return null
  return chapters.value.find((c) => c.id === resumeChapterId.value) || chapters.value[0]
})

async function loadChapters() {
  loading.value = true
  try {
    const res = await apiFetch(`/api/comics/${props.comic.id}/chapters`)
    chapters.value = res.chapters || []
    resumeChapterId.value = res.resume_chapter_id || chapters.value[0]?.id || 0
  } catch {
    chapters.value = []
  } finally {
    loading.value = false
  }
}

function openChapter(ch) {
  emit('select-chapter', {
    comic: props.comic,
    chapter: ch,
    chapters: chapters.value,
  })
}

defineExpose({ reload: loadChapters })

onMounted(loadChapters)
</script>

<style scoped>
.chap-modal {
  max-width: 780px;
  width: 94vw;
  max-height: 86vh;
  padding: 20px;
  display: flex;
  flex-direction: column;
}
.chap-header {
  display: flex;
  gap: 16px;
  padding-bottom: 16px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  margin-bottom: 14px;
}
.chap-cover-wrap {
  width: 92px;
  height: 128px;
  border-radius: 10px;
  overflow: hidden;
  flex-shrink: 0;
  background: #141923;
}
.chap-cover-wrap img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.chap-cover-ph {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 6px;
  font-size: 11px;
  color: var(--muted);
  text-align: center;
}
.chap-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
}
.chap-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.chap-title-row h3 {
  font-size: 16px;
  line-height: 1.35;
  margin: 0;
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}
.rank-chip {
  background: var(--accent);
  color: #090b10;
  font-weight: 800;
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 6px;
  flex-shrink: 0;
}
.chap-meta {
  font-size: 13px;
  color: var(--muted);
  margin: 6px 0 10px;
}
.chap-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.chap-list {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-right: 4px;
}
.chap-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid rgba(255, 255, 255, 0.06);
  cursor: pointer;
  transition: background 0.15s, border-color 0.15s;
}
.chap-item:hover {
  background: rgba(255, 255, 255, 0.09);
  border-color: rgba(229, 169, 60, 0.45);
}
.chap-item.active {
  border-color: rgba(229, 169, 60, 0.7);
  background: rgba(229, 169, 60, 0.08);
}
.chap-thumb {
  width: 48px;
  height: 64px;
  border-radius: 6px;
  overflow: hidden;
  background: #141923;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  color: var(--muted);
}
.chap-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.chap-body {
  flex: 1;
  min-width: 0;
}
.chap-item-title {
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.4;
  word-break: break-word;
}
.chap-idx {
  color: var(--accent);
  margin-right: 6px;
}
.chap-item-meta {
  font-size: 12px;
  color: var(--muted);
  margin-top: 4px;
}
.chap-prog {
  margin-top: 6px;
  height: 3px;
  border-radius: 2px;
  background: rgba(255, 255, 255, 0.1);
  overflow: hidden;
}
.chap-prog-fill {
  height: 100%;
  background: var(--accent);
}
</style>
