<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { riskPoints } from '@/content/risk'

// Shown after every login. It stays until the user accepts it or logs out,
// so clicking outside it or pressing Escape does not close it.
defineEmits(['accept', 'logout'])

const acceptButton = ref(null)

onMounted(() => {
  document.body.style.overflow = 'hidden' // the page behind does not scroll
  acceptButton.value?.focus()
})
onBeforeUnmount(() => {
  document.body.style.overflow = ''
})
</script>

<template>
  <div class="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm">
    <div
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="risk_modal_title"
      aria-describedby="risk_modal_text"
      class="w-full max-w-lg max-h-full flex flex-col rounded-xl border border-red-900/50 bg-sm-panel shadow-2xl"
    >
      <header class="px-6 py-4 border-b border-red-900/40">
        <h2 id="risk_modal_title" class="text-base font-extrabold text-red-300">Risk warning</h2>
        <p class="mt-1 text-xs text-sm-muted">Please read this before you continue.</p>
      </header>

      <div id="risk_modal_text" class="px-6 py-5 space-y-3 overflow-y-auto text-sm text-gray-400 leading-relaxed">
        <p v-for="point in riskPoints" :key="point.title">
          <strong class="text-white font-semibold">{{ point.title }}</strong> {{ point.text }}
        </p>
      </div>

      <footer class="flex flex-col-reverse sm:flex-row sm:items-center sm:justify-between gap-3 px-6 py-4 border-t border-sm-line">
        <button
          type="button"
          class="h-11 px-4 rounded-lg text-xs font-semibold text-sm-muted hover:text-white cursor-pointer"
          @click="$emit('logout')"
        >
          Log out
        </button>
        <button
          ref="acceptButton"
          type="button"
          class="h-11 px-6 rounded-lg bg-sm-teal hover:bg-emerald-400 text-black text-sm font-extrabold transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sm-teal/50"
          @click="$emit('accept')"
        >
          I understand the risks
        </button>
      </footer>
    </div>
  </div>
</template>
