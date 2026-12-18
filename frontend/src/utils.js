export function formatTime(sec) {
  const s = Math.max(0, Math.floor(sec || 0))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const r = s % 60
  const mm = String(m).padStart(2, '0')
  const ss = String(r).padStart(2, '0')
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`
}

export function formatBytes(bytes) {
  if (!bytes) return ''
  const gb = bytes / (1024 * 1024 * 1024)
  if (gb >= 1) return `${gb.toFixed(2)} GB`
  return `${(bytes / (1024 * 1024)).toFixed(0)} MB`
}

export function formatResolution(width, height) {
  if (!height) return ''
  if (height >= 2000 || width >= 3800) return '4K'
  if (height >= 1000 || width >= 1900) return '1080P'
  if (height >= 700) return '720P'
  return `${height}P`
}

export function formatRemain(pos, dur) {
  const rem = Math.max(0, Math.floor((dur || 0) - (pos || 0)))
  if (rem < 60) return '即将播完'
  const h = Math.floor(rem / 3600)
  const m = Math.floor((rem % 3600) / 60)
  return h > 0 ? `剩余 ${h}小时${m}分` : `剩余 ${m} 分钟`
}
