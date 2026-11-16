<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'

// A short video showing how to create an exchange API key. It opens by itself
// the first time a user visits Exchanges, and from "Watch the guide" after that.
const emit = defineEmits(['close'])

const closeButton = ref(null)

function onKey(event) {
  if (event.key === 'Escape') emit('close')
}

onMounted(() => {
  document.body.style.overflow = 'hidden'
  window.addEventListener('keydown', onKey)
  closeButton.value?.focus()
})
onBeforeUnmount(() => {
  document.body.style.overflow = ''
  window.removeEventListener('keydown', onKey)
})
</script>

<template>
  <div
    class="fixed inset-0 z-40 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm"
    @click.self="emit('close')"
  >
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="guide_title"
      class="w-full max-w-3xl max-h-full flex flex-col rounded-xl border border-sm-line bg-sm-panel shadow-2xl"
    >
      <header class="flex items-start justify-between gap-4 px-6 py-4 border-b border-sm-line">
        <div>
          <h2 id="guide_title" class="text-base font-extrabold">How to create your Bybit API key</h2>
          <p class="mt-1 text-xs text-sm-muted">A 1-minute guide recorded on Bybit, no sound. Pause it whenever you need to.</p>
        </div>
        <button
          type="button"
          class="shrink-0 h-9 px-3 rounded-lg border border-sm-line text-xs font-semibold text-sm-muted hover:text-white hover:border-[#35423c] cursor-pointer"
          @click="emit('close')"
        >
          Close
        </button>
      </header>

      <div class="p-4 overflow-y-auto">
        <video
          class="w-full aspect-[1280/808] rounded-lg bg-black border border-sm-line"
          src="/guides/bybit-api-key.mp4"
          poster="/guides/bybit-api-key-poster.jpg"
          controls
          autoplay
          muted
          playsinline
          preload="metadata"
        >
          Your browser cannot play this video. The same steps are on the Help page.
        </video>
      </div>

      <footer class="flex flex-col-reverse sm:flex-row sm:items-center sm:justify-between gap-3 px-6 py-4 border-t border-sm-line">
        <RouterLink :to="{ name: 'help' }" class="text-xs font-bold text-sm-teal hover:underline">
          Read the steps instead
        </RouterLink>
        <button
          ref="closeButton"
          type="button"
          class="h-11 px-6 rounded-lg bg-sm-teal hover:bg-emerald-400 text-black text-sm font-extrabold transition-colors cursor-pointer"
          @click="emit('close')"
        >
          Got it, connect my exchange
        </button>
      </footer>
    </div>
  </div>
</template>
