import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

// Run once on entry, immediately on return, and periodically while visible.
export function useVisiblePolling(refresh, intervalMs, source) {
  const visible = ref(!document.hidden)
  let timer
  let generation = 0

  async function restart() {
    clearTimeout(timer)
    const current = ++generation
    visible.value = !document.hidden
    if (!visible.value) return
    try {
      await refresh()
    } finally {
      if (current === generation && !document.hidden) timer = setTimeout(restart, intervalMs)
    }
  }

  if (source) watch(source, restart)
  onMounted(() => {
    document.addEventListener('visibilitychange', restart)
    restart()
  })
  onBeforeUnmount(() => {
    generation++
    clearTimeout(timer)
    document.removeEventListener('visibilitychange', restart)
  })
  return visible
}
