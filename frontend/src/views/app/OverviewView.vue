<script setup>
import { computed, ref } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { useTradingStore } from '@/stores/trading'
import NavIcon from '@/components/app/NavIcon.vue'
import TradingChart from '@/components/TradingChart.vue'

const auth = useAuthStore()
const trading = useTradingStore()

// Disconnecting an exchange asks for a second click, on the same row.
const confirmingId = ref(null)
const disconnectingId = ref(null)
const disconnectError = ref('')

async function disconnect(item) {
  if (confirmingId.value !== item.id) {
    confirmingId.value = item.id
    disconnectError.value = ''
    return
  }
  disconnectingId.value = item.id
  try {
    await trading.disconnect(item.id)
  } catch (error) {
    disconnectError.value = error.data?.detail ? error.message : 'Cannot reach the server. Is the backend running?'
  } finally {
    disconnectingId.value = null
    confirmingId.value = null
  }
}

// Where the user is in getting the bot running.
const steps = computed(() => [
  {
    title: 'Create your account',
    detail: `Account ID ${auth.accountId}`,
    state: 'done',
  },
  {
    title: 'Connect an exchange',
    detail: trading.hasExchange ? 'Connected' : 'Paste a trade-only API key',
    state: trading.hasExchange ? 'done' : 'current',
  },
  {
    title: 'Start the bot',
    detail: trading.hasExchange ? 'Ready when you are' : 'Unlocks after an exchange is connected',
    state: trading.botRunning ? 'done' : trading.hasExchange ? 'current' : 'locked',
  },
])

const status = computed(() => {
  if (trading.botRunning) {
    return {
      headline: 'Your bot is running',
      text: 'It is watching the market and managing trades on your exchange.',
      action: { label: 'Open bot', to: { name: 'bot' } },
    }
  }
  if (trading.hasExchange) {
    return {
      headline: 'Your bot is ready to start',
      text: 'Your exchange is connected. Start the bot when you want it to begin trading.',
      action: { label: 'Open bot', to: { name: 'bot' } },
    }
  }
  return {
    headline: 'Your bot is not running yet',
    text: 'Connect an exchange so the bot has an account to trade on. It needs a key that can trade, never one that can withdraw.',
    action: { label: 'Connect an exchange', to: { name: 'exchanges' } },
  }
})

// The chart names no exchange until one is connected. After that it shows
// that exchange's own BTCUSDT futures market when TradingView has it.
const exchangeSymbols = { Bybit: 'BYBIT:BTCUSDT.P' }

const market = computed(() => {
  const connected = trading.exchanges[0]
  const symbol = connected && exchangeSymbols[connected.exchange_name]
  if (symbol) {
    return {
      symbol,
      title: 'BTCUSDT perpetual',
      caption: `${connected.exchange_name}, 15 minute candles`,
    }
  }
  return { symbol: 'CRYPTO:BTCUSD', title: 'Bitcoin / US Dollar', caption: '15 minute candles' }
})

// Filled from the exchange once one is connected.
const figures = ['Balance', 'Open positions', 'Profit today', 'Trades today']
</script>

<template>
  <div class="space-y-5">
    <!-- Bot status and setup progress -->
    <section class="panel overflow-hidden">
      <div class="flex flex-col md:flex-row md:items-center md:justify-between gap-5 p-6 lg:p-7">
        <div class="max-w-xl">
          <h2 class="text-xl lg:text-2xl font-extrabold tracking-tight">{{ status.headline }}</h2>
          <p class="mt-2 text-sm text-sm-muted leading-relaxed">{{ status.text }}</p>
        </div>
        <RouterLink
          :to="status.action.to"
          class="shrink-0 inline-flex items-center justify-center h-12 px-6 rounded-lg bg-sm-teal hover:bg-emerald-400 text-black text-sm font-extrabold transition-colors"
        >
          {{ status.action.label }}
        </RouterLink>
      </div>

      <ol class="grid sm:grid-cols-3 border-t border-sm-line">
        <li
          v-for="(step, index) in steps"
          :key="step.title"
          class="flex items-start gap-3 px-6 py-4 border-sm-line max-sm:border-b max-sm:last:border-b-0 sm:border-r sm:last:border-r-0"
          :class="step.state === 'current' ? 'bg-sm-teal/[0.06]' : ''"
        >
          <span
            class="grid place-items-center w-7 h-7 shrink-0 rounded-full text-xs font-extrabold"
            :class="{
              'bg-sm-teal text-black': step.state === 'done',
              'border-2 border-sm-teal text-sm-teal': step.state === 'current',
              'border border-[#35423c] text-[#56615c]': step.state === 'locked',
            }"
          >
            <NavIcon v-if="step.state === 'done'" name="check" class="w-4 h-4" />
            <NavIcon v-else-if="step.state === 'locked'" name="lock" class="w-3.5 h-3.5" />
            <template v-else>{{ index + 1 }}</template>
          </span>
          <div class="min-w-0">
            <p class="text-sm font-bold" :class="step.state === 'locked' ? 'text-sm-muted' : 'text-white'">
              {{ step.title }}
            </p>
            <p class="mt-0.5 text-xs text-sm-muted truncate">{{ step.detail }}</p>
          </div>
        </li>
      </ol>
    </section>

    <!-- Account figures -->
    <section class="panel" aria-label="Account figures">
      <dl class="grid grid-cols-2 lg:grid-cols-4">
        <div
          v-for="(label, index) in figures"
          :key="label"
          class="px-6 py-5 border-sm-line"
          :class="[
            index % 2 === 0 ? 'border-r' : 'lg:border-r',
            index < 2 ? 'max-lg:border-b' : '',
            index === 3 ? 'lg:border-r-0' : '',
          ]"
        >
          <dt class="text-xs font-semibold text-sm-muted">{{ label }}</dt>
          <dd class="mt-2 text-2xl font-extrabold tabular-nums text-[#3d4843]">—</dd>
        </div>
      </dl>
      <p class="px-6 py-3 border-t border-sm-line text-xs text-sm-muted">
        These fill in from your exchange once it is connected.
      </p>
    </section>

    <div class="grid lg:grid-cols-3 gap-5">
      <!-- Market -->
      <section class="panel lg:col-span-2 flex flex-col overflow-hidden">
        <header class="flex items-baseline justify-between gap-3 px-6 py-4 border-b border-sm-line">
          <h2 class="text-sm font-bold">{{ market.title }}</h2>
          <p class="text-xs text-sm-muted">{{ market.caption }}</p>
        </header>
        <div class="h-[360px]">
          <TradingChart :key="market.symbol" :symbol="market.symbol" />
        </div>
      </section>

      <!-- Exchanges -->
      <section class="panel flex flex-col">
        <header class="px-6 py-4 border-b border-sm-line">
          <h2 class="text-sm font-bold">Exchanges</h2>
        </header>
        <!-- Exchange names appear only once one is connected. -->
        <ul v-if="trading.hasExchange" class="flex-1 divide-y divide-sm-line">
          <li v-for="item in trading.exchanges" :key="item.id" class="flex items-center gap-3 px-6 py-4">
            <span
              class="grid place-items-center w-9 h-9 shrink-0 rounded-lg bg-white/[0.05] text-sm font-extrabold text-white"
              aria-hidden="true"
            >
              {{ item.exchange_name[0] }}
            </span>
            <div class="min-w-0 flex-1">
              <p class="text-sm font-semibold">{{ item.exchange_name }}</p>
              <p class="text-xs text-sm-teal">Connected</p>
            </div>
            <button
              v-if="confirmingId === item.id"
              type="button"
              class="h-8 px-2 text-xs font-semibold text-sm-muted hover:text-white cursor-pointer"
              @click="confirmingId = null"
            >
              Cancel
            </button>
            <button
              type="button"
              :disabled="disconnectingId === item.id"
              class="h-8 px-3 shrink-0 rounded-lg border text-xs font-semibold transition-colors cursor-pointer disabled:opacity-60"
              :class="
                confirmingId === item.id
                  ? 'border-red-900/60 bg-red-900/25 text-red-200'
                  : 'border-sm-line text-sm-muted hover:text-white hover:border-[#35423c]'
              "
              @click="disconnect(item)"
            >
              {{ confirmingId === item.id ? 'Confirm' : 'Disconnect' }}
            </button>
          </li>
          <li v-if="disconnectError" role="alert" class="px-6 py-3 text-xs font-semibold text-red-200">
            {{ disconnectError }}
          </li>
        </ul>
        <div v-else class="flex-1 flex flex-col items-center justify-center px-6 py-10 text-center">
          <span class="grid place-items-center w-11 h-11 rounded-full border border-[#35423c] text-[#56615c]">
            <NavIcon name="exchanges" class="w-5 h-5" />
          </span>
          <p class="mt-4 text-sm font-semibold">No exchange connected</p>
          <p class="mt-1 text-xs text-sm-muted leading-relaxed max-w-[15rem]">
            Connect one and it will show here with its balance.
          </p>
          <RouterLink :to="{ name: 'exchanges' }" class="mt-4 text-xs font-bold text-sm-teal hover:underline">
            Connect an exchange
          </RouterLink>
        </div>
        <p class="flex items-start gap-2 px-6 py-4 border-t border-sm-line text-xs text-sm-muted leading-relaxed">
          <NavIcon name="shield" class="w-4 h-4 shrink-0 text-sm-teal mt-px" />
          Your funds stay on your exchange. SM7X never needs withdrawal permission.
        </p>
      </section>
    </div>

    <!-- Recent trades -->
    <section class="panel">
      <header class="flex items-center justify-between gap-3 px-6 py-4 border-b border-sm-line">
        <h2 class="text-sm font-bold">Recent trades</h2>
        <RouterLink :to="{ name: 'trades' }" class="text-xs font-bold text-sm-teal hover:underline">All trades</RouterLink>
      </header>
      <div class="px-6 py-10 text-center">
        <p class="text-sm font-semibold">No trades yet</p>
        <p class="mt-1 text-xs text-sm-muted">Trades your bot places will be listed here.</p>
      </div>
    </section>
  </div>
</template>
