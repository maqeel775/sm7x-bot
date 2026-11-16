<script setup>
import { useTradingStore } from '@/stores/trading'
import NavIcon from '@/components/app/NavIcon.vue'

const trading = useTradingStore()
</script>

<template>
  <div class="grid lg:grid-cols-3 gap-5 items-start">
    <section class="panel lg:col-span-2">
      <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-5 p-6 lg:p-7">
        <div>
          <p class="flex items-center gap-2 text-xs font-semibold text-sm-muted">
            <span class="w-2 h-2 rounded-full" :class="trading.botRunning ? 'bg-sm-teal' : 'bg-[#56615c]'"></span>
            Status
          </p>
          <h2 class="mt-2 text-2xl font-extrabold tracking-tight">
            {{ trading.botRunning ? 'Running' : 'Not running' }}
          </h2>
          <p class="mt-2 text-sm text-sm-muted leading-relaxed max-w-md">
            <template v-if="trading.hasExchange">Start the bot when you want it to begin trading.</template>
            <template v-else>The bot needs a connected exchange before it can start.</template>
          </p>
        </div>

        <RouterLink
          v-if="!trading.hasExchange"
          :to="{ name: 'exchanges' }"
          class="shrink-0 inline-flex items-center justify-center h-12 px-6 rounded-lg bg-sm-teal hover:bg-emerald-400 text-black text-sm font-extrabold transition-colors"
        >
          Connect an exchange
        </RouterLink>
        <button
          v-else
          type="button"
          disabled
          class="shrink-0 h-12 px-6 rounded-lg bg-sm-teal text-black text-sm font-extrabold opacity-50 cursor-not-allowed"
        >
          Start bot
        </button>
      </div>
    </section>

    <aside class="panel">
      <header class="px-6 py-4 border-b border-sm-line">
        <h2 class="text-sm font-bold">Needed to start</h2>
      </header>
      <ul class="p-6 space-y-4 text-sm">
        <li class="flex items-center gap-3">
          <NavIcon name="check" class="w-4 h-4 shrink-0 text-sm-teal" />
          Account created
        </li>
        <li class="flex items-center gap-3" :class="trading.hasExchange ? '' : 'text-sm-muted'">
          <NavIcon
            :name="trading.hasExchange ? 'check' : 'lock'"
            class="w-4 h-4 shrink-0"
            :class="trading.hasExchange ? 'text-sm-teal' : 'text-[#56615c]'"
          />
          Exchange connected
        </li>
      </ul>
    </aside>
  </div>
</template>
