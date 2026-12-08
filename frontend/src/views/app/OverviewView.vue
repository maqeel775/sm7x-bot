<script setup>
import { useVisiblePolling } from '@/services/useVisiblePolling'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '@/services/api'
import { useAuthStore } from '@/stores/auth'
import { useTradingStore } from '@/stores/trading'
import NavIcon from '@/components/app/NavIcon.vue'
import PositionChart from '@/components/PositionChart.vue'
import TradeTable from '@/components/app/TradeTable.vue'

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

// Keep the read-only Overview snapshot local so a late response cannot overwrite
// a plan the user has just activated on the Exchanges page.
const plan = ref(undefined)
const planError = ref(false)
onMounted(async () => {
  try {
    plan.value = (await api.get('/subscription')).subscription
  } catch {
    planError.value = true
  }
})
const setupKnown = computed(() => plan.value !== undefined && trading.loaded)
const canStart = computed(() => plan.value?.active && trading.hasExchange)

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
    title: 'Choose a plan',
    detail: plan.value?.active ? plan.value.name : 'The plan follows your balance',
    state: plan.value?.active ? 'done' : trading.hasExchange ? 'current' : 'locked',
  },
  {
    title: 'Start the bot',
    detail: trading.botRunning ? 'Running' : canStart.value ? 'Ready when you are' : 'Complete setup first',
    state: trading.botRunning ? 'done' : canStart.value ? 'current' : 'locked',
  },
])

const setupComplete = computed(() => steps.value.every(step => step.state === 'done'))
const showSetup = ref(false)

const status = computed(() => {
  if (trading.botRunning) {
    return {
      headline: 'Your bot is running',
      text: 'It is watching the market and managing trades on your exchange.',
      action: { label: 'Open bot', to: { name: 'bot' } },
    }
  }
  if (!setupKnown.value) {
    return {
      headline: 'Account setup',
      text: planError.value ? 'Your plan could not be loaded.' : 'Checking your account…',
      action: planError.value ? { label: 'View plans', to: { name: 'exchanges' } } : null,
    }
  }
  if (!trading.hasExchange) {
    return {
      headline: 'Your bot is not running yet',
      text: 'Connect an exchange first. It needs a key that can trade, never one that can withdraw. Then choose the plan for your balance.',
      action: { label: 'Connect an exchange', to: { name: 'exchanges' } },
    }
  }
  if (!plan.value?.active) {
    return {
      headline: plan.value ? 'Your trading plan has ended' : 'Choose your trading plan',
      text: plan.value ? 'Choose a plan to start trading again.' : 'Your exchange is connected. Choose the plan for your balance.',
      action: { label: 'Choose a plan', to: { name: 'exchanges' } },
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

const market = computed(() => {
  const exchange = trading.exchanges[0]
  if (exchange) {
    return { title: 'BTCUSDT perpetual', caption: exchange.exchange_name + ' · UTC' }
  }
  return { symbol: 'CRYPTO:BTCUSD', title: 'Bitcoin / US Dollar', caption: '15 minute candles' }
})

// ---- Live figures from the connected exchange --------------------------------
// The first connected exchange is shown. Figures refresh every 30 seconds while
// this page is open, and on demand.
const REFRESH_MS = 30000
const connected = computed(() => trading.exchanges[0] || null)
const summary = computed(() => (connected.value ? trading.summaries[connected.value.id] : null))
const loading = ref(false)
const loadError = ref('')

async function refresh() {
  if (!connected.value || loading.value) return
  loading.value = true
  try {
    await trading.loadSummary(connected.value.id)
    loadError.value = ''
  } catch (error) {
    loadError.value = error.data?.detail ? error.message : 'Cannot reach the server. Is the backend running?'
  } finally {
    loading.value = false
  }
}

watch(() => connected.value?.id, () => { loadError.value = '' })
useVisiblePolling(refresh, REFRESH_MS, () => connected.value?.id)

// History stays available even after an exchange is disconnected.
const recentReport = ref(null)
const recentLoading = ref(false)
const recentError = ref('')
let recentRequest = 0
let active = true
let midnightTimer
async function refreshRecentTrades() {
  const request = ++recentRequest
  recentLoading.value = true
  try {
    const report = await trading.loadDailyTrades('', 0, 5)
    if (!active || request !== recentRequest) return
    recentReport.value = report
    recentError.value = ''
  } catch {
    if (active && request === recentRequest) recentError.value = 'Could not load recent trades. Please retry.'
  } finally {
    if (active && request === recentRequest) recentLoading.value = false
  }
}
watch(() => auth.accountId, () => {
  recentReport.value = null
  recentError.value = ''
  ++recentRequest
})
useVisiblePolling(() => auth.isLoggedIn && refreshRecentTrades(), REFRESH_MS, () => auth.accountId)
function scheduleRecentMidnight() {
  const now = new Date()
  const next = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1)
  midnightTimer = setTimeout(() => {
    recentReport.value = null
    if (auth.isLoggedIn && !document.hidden) refreshRecentTrades()
    scheduleRecentMidnight()
  }, next - now.getTime() + 100)
}
scheduleRecentMidnight()
onBeforeUnmount(() => {
  active = false
  clearTimeout(midnightTimer)
})

const quoteFormat = new Intl.NumberFormat('en-US', { maximumSignificantDigits: 15 })
const formatQuote = (value) => value == null ? '—' : quoteFormat.format(value)
const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' })
const money = (value) => (value === null || value === undefined ? '—' : usd.format(value))
const signedMoney = (value) =>
  value === null || value === undefined ? '—' : (value > 0 ? '+' : '') + usd.format(value)
const tone = (value) => (value > 0 ? 'text-sm-teal' : value < 0 ? 'text-red-300' : 'text-white')
const updatedAt = computed(() =>
  summary.value ? new Date(summary.value.updated_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '',
)

// Side panel details: margin in use and today's scorecard, from the same summary.
const shortDate = (value) =>
  value ? new Date(value).toLocaleDateString('en-GB', { timeZone: 'UTC', day: 'numeric', month: 'short', year: 'numeric' }) : '—'
const margin = computed(() => {
  const b = summary.value?.balance
  if (!b || b.total_equity == null || b.available == null || b.total_equity <= 0) return null
  const used = Math.max(0, b.total_equity - b.available)
  return { used, equity: b.total_equity, percent: Math.min(100, (used / b.total_equity) * 100) }
})
const scorecard = computed(() => summary.value?.today || null)
const keyExpiry = (item) => {
  if (!item.expires_at) return 'No expiry'
  const days = Math.ceil((new Date(item.expires_at).getTime() - Date.now()) / 86400000)
  return days < 0 ? 'Expired' : days === 0 ? 'Expires today' : `${days} day${days === 1 ? '' : 's'} left`
}

// The four tiles. Dashes until an exchange is connected and has answered.
const figures = computed(() => {
  const s = summary.value
  if (!s) {
    return ['Balance', 'Open positions', 'Profit today', 'Trades today'].map((label) => ({ label, value: '—', empty: true }))
  }
  const positions = s.positions
  return [
    {
      label: s.balance.account ? `Balance · ${s.balance.account}` : 'Balance',
      value: money(s.balance.total_equity),
      note: `Available ${money(s.balance.available)}`,
    },
    {
      label: 'Bot positions',
      value: positions === null ? '—' : String(positions.length),
      note: `Unrealised ${signedMoney(s.unrealised_pnl)}`,
      noteClass: tone(s.unrealised_pnl),
    },
    {
      label: 'Bot profit today',
      value: signedMoney(s.profit_today),
      valueClass: s.profit_today === null ? '' : tone(s.profit_today),
      note: 'Closed since 00:00 UTC',
    },
    {
      label: 'Bot trades today',
      value: s.trades_today === null ? '—' : String(s.trades_today),
      note: 'Opened since 00:00 UTC',
    },
  ]
})
</script>

<template>
  <div class="space-y-5">
    <!-- Bot status and setup progress -->
    <section class="panel overflow-hidden">
      <div class="flex flex-col md:flex-row md:items-center md:justify-between gap-4 p-4 sm:gap-5 sm:p-6 lg:p-7">
        <div class="max-w-xl">
          <h2 class="text-xl lg:text-2xl font-extrabold tracking-tight">{{ status.headline }}</h2>
          <p class="mt-2 text-sm text-sm-muted leading-relaxed">{{ status.text }}</p>
        </div>
        <RouterLink
          v-if="status.action"
          :to="status.action.to"
          class="shrink-0 inline-flex items-center justify-center h-12 px-6 rounded-lg bg-sm-teal hover:bg-teal-300 text-black text-sm font-extrabold transition-colors"
        >
          {{ status.action.label }}
        </RouterLink>
      </div>

      <button
        v-if="setupComplete"
        type="button"
        class="flex min-h-11 w-full items-center gap-2 border-t border-sm-line px-4 text-xs font-semibold text-sm-muted sm:hidden"
        :aria-expanded="showSetup"
        aria-controls="setup-steps"
        @click="showSetup = !showSetup"
      >
        <NavIcon name="check" class="size-4 text-sm-teal" />
        Setup complete
        <span aria-hidden="true" class="ml-auto">{{ showSetup ? '−' : '+' }}</span>
      </button>
      <ol v-if="setupKnown" id="setup-steps" class="sm:grid sm:grid-cols-2 xl:grid-cols-4 border-t border-sm-line" :class="{ 'max-sm:hidden': setupComplete && !showSetup }">
        <li
          v-for="(step, index) in steps"
          :key="step.title"
          class="flex items-start gap-3 px-4 py-3 sm:px-6 sm:py-4 border-sm-line max-sm:border-b max-sm:last:border-b-0 sm:border-r sm:last:border-r-0"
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

    <!-- Connected account and live figures -->
    <section class="panel" aria-label="Account figures">
      <header
        v-if="connected"
        class="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 px-4 sm:px-6 py-4 border-b border-sm-line"
      >
        <div class="flex items-center gap-3 min-w-0">
          <span
            class="grid place-items-center w-10 h-10 shrink-0 rounded-lg bg-white/[0.05] text-sm font-extrabold"
            aria-hidden="true"
          >
            {{ connected.exchange_name[0] }}
          </span>
          <div class="min-w-0">
            <p class="flex flex-wrap items-center gap-2 text-sm font-bold">
              {{ auth.displayName }}'s {{ connected.exchange_name }} account
              <span
                v-if="summary && summary.account.network !== 'main site'"
                class="px-2 py-0.5 rounded-full border border-amber-400/40 bg-amber-400/10 text-[11px] font-semibold text-amber-300 capitalize"
              >
                {{ summary.account.network }}
              </span>
            </p>
            <p class="mt-0.5 text-xs text-sm-muted truncate">
              <template v-if="summary">
                <template v-if="summary.account.uid">UID <span class="font-mono text-gray-300">{{ summary.account.uid }}</span> · </template>
                {{ summary.account.account_type }} ·
                <template v-if="summary.account.key_name">key "{{ summary.account.key_name }}" </template>
                ending <span class="font-mono text-gray-300">{{ connected.api_key_hint }}</span>
              </template>
              <template v-else>Key ending <span class="font-mono text-gray-300">{{ connected.api_key_hint }}</span></template>
            </p>
          </div>
        </div>
        <div class="flex w-full items-center justify-between gap-3 text-xs text-sm-muted sm:w-auto">
          <span v-if="loading" role="status">Updating from {{ connected.exchange_name }}</span>
          <span v-else-if="updatedAt">Updated {{ updatedAt }}</span>
          <button
            type="button"
            :disabled="loading"
            class="h-11 sm:h-8 px-3 rounded-lg border border-sm-line font-semibold hover:text-white hover:border-[#35423c] transition-colors cursor-pointer disabled:opacity-60 disabled:cursor-progress"
            @click="refresh"
          >
            Refresh
          </button>
        </div>
      </header>

      <ul
        v-if="summary && summary.warnings && summary.warnings.length"
        role="alert"
        class="px-6 py-3 space-y-1 border-b border-red-900/50 bg-red-900/25 text-xs font-semibold text-red-200"
      >
        <li v-for="warning in summary.warnings" :key="warning">{{ warning }}</li>
      </ul>

      <p
        v-if="loadError"
        role="alert"
        class="px-6 py-3 border-b border-red-900/50 bg-red-900/20 text-xs font-semibold text-red-200"
      >
        {{ loadError }}
      </p>

      <dl class="grid grid-cols-2 lg:grid-cols-4">
        <div
          v-for="(item, index) in figures"
          :key="item.label"
          class="min-w-0 px-3 sm:px-6 py-5 border-sm-line"
          :class="[
            index % 2 === 0 ? 'border-r' : 'lg:border-r',
            index < 2 ? 'max-lg:border-b' : '',
            index === 3 ? 'lg:border-r-0' : '',
          ]"
        >
          <dt class="text-xs font-semibold text-sm-muted">{{ item.label }}</dt>
          <dd
            class="mt-2 text-lg sm:text-2xl font-extrabold tabular-nums [overflow-wrap:anywhere]"
            :class="item.empty ? 'text-[#3d4843]' : item.valueClass || 'text-white'"
          >
            {{ item.value }}
          </dd>
          <dd v-if="item.note" class="mt-1 text-xs tabular-nums" :class="item.noteClass || 'text-sm-muted'">
            {{ item.note }}
          </dd>
        </div>
      </dl>

      <!-- Open positions -->
      <div v-if="summary && summary.positions && summary.positions.length" class="border-t border-sm-line overflow-x-auto">
        <table class="w-full text-sm tabular-nums">
          <thead class="text-xs text-sm-muted">
            <tr class="text-left">
              <th class="px-6 py-3 font-semibold">Position</th>
              <th class="px-3 py-3 font-semibold text-right">Size</th>
              <th class="px-3 py-3 font-semibold text-right">Entry</th>
              <th class="px-3 py-3 font-semibold text-right">Mark</th>
              <th class="px-6 py-3 font-semibold text-right">Unrealised</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-sm-line border-t border-sm-line">
            <tr v-for="position in summary.positions" :key="position.symbol + position.side">
              <td class="px-6 py-3 font-semibold whitespace-nowrap">
                {{ position.symbol }}
                <span
                  class="ml-2 text-xs font-bold"
                  :class="position.side === 'Buy' ? 'text-sm-teal' : 'text-red-300'"
                >
                  {{ position.side === 'Buy' ? 'Long' : 'Short' }}<template v-if="position.leverage"> {{ position.leverage }}x</template>
                </span>
              </td>
              <td class="px-3 py-3 text-right">{{ position.size }}</td>
              <td class="px-3 py-3 text-right">{{ formatQuote(position.entry_price) }}</td>
              <td class="px-3 py-3 text-right">{{ formatQuote(position.mark_price) }}</td>
              <td class="px-6 py-3 text-right font-semibold" :class="tone(position.unrealised_pnl)">
                {{ signedMoney(position.unrealised_pnl) }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <p v-if="!connected" class="px-6 py-3 border-t border-sm-line text-xs text-sm-muted">
        These fill in from your exchange once it is connected.
      </p>
      <p v-else-if="summary" class="px-6 py-3 border-t border-sm-line text-xs text-sm-muted">
        Positions, profit and trades count only what the SM7X bot opened. Trades you place yourself on
        {{ connected.exchange_name }} are not included.
      </p>
      <p
        v-else-if="summary && summary.notes && summary.notes.length"
        class="px-6 py-3 border-t border-sm-line text-xs text-amber-300"
      >
        Some figures could not be loaded: {{ summary.notes.join(' ') }}
      </p>
    </section>

    <div class="grid lg:grid-cols-3 gap-5">
      <PositionChart :key="connected?.id || 'offline'" :positions="summary?.positions || []" :fallback="market" />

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
              <p class="text-xs text-sm-teal">
                Connected<span v-if="summary" class="text-sm-muted capitalize"> · {{ summary.account.network }}</span>
              </p>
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

          <!-- Today's scorecard -->
          <li class="px-6 py-5">
            <div class="flex items-baseline justify-between gap-3">
              <h3 class="text-xs font-semibold text-sm-muted">Today's scorecard · UTC</h3>
              <span v-if="scorecard" class="text-[11px] text-sm-muted tabular-nums">{{ scorecard.closed }} closed</span>
            </div>
            <div class="mt-3 flex items-end justify-between gap-4">
              <div>
                <p class="text-3xl font-extrabold tabular-nums" :class="scorecard?.win_rate == null ? 'text-[#3d4843]' : 'text-white'">
                  {{ scorecard?.win_rate == null ? '—' : `${Math.round(scorecard.win_rate)}%` }}
                </p>
                <p class="mt-1 text-[11px] text-sm-muted">Win rate</p>
              </div>
              <p class="text-xs tabular-nums text-right">
                <span class="font-bold text-sm-teal">{{ scorecard ? scorecard.wins : '—' }} won</span>
                <span class="text-sm-muted"> · </span>
                <span class="font-bold text-red-300">{{ scorecard ? scorecard.losses : '—' }} lost</span>
              </p>
            </div>
            <div
              class="mt-3 flex h-1.5 overflow-hidden rounded-full bg-white/[0.06]"
              role="img"
              :aria-label="scorecard ? `${scorecard.wins} won, ${scorecard.losses} lost` : 'No closed trades yet'"
            >
              <div v-if="scorecard && scorecard.wins + scorecard.losses" class="bg-sm-teal" :style="{ width: `${(scorecard.wins / (scorecard.wins + scorecard.losses)) * 100}%` }" />
              <div v-if="scorecard && scorecard.wins + scorecard.losses" class="bg-red-400/70 flex-1" />
            </div>
            <dl class="mt-4 grid grid-cols-2 gap-3 text-xs tabular-nums">
              <div class="rounded-lg bg-white/[0.025] px-3 py-2.5">
                <dt class="text-[11px] text-sm-muted">Gross profit</dt>
                <dd class="mt-1 font-bold text-sm-teal">{{ scorecard ? signedMoney(scorecard.profit) : '—' }}</dd>
              </div>
              <div class="rounded-lg bg-white/[0.025] px-3 py-2.5">
                <dt class="text-[11px] text-sm-muted">Gross loss</dt>
                <dd class="mt-1 font-bold text-red-300">{{ scorecard ? signedMoney(scorecard.loss) : '—' }}</dd>
              </div>
            </dl>
            <p v-if="scorecard?.half_closes" class="mt-3 text-[11px] text-sm-muted">
              Includes {{ scorecard.half_closes }} partial {{ scorecard.half_closes === 1 ? 'close' : 'closes' }} booked today.
            </p>
          </li>

          <!-- Margin in use -->
          <li class="px-6 py-5">
            <div class="flex items-baseline justify-between gap-3">
              <h3 class="text-xs font-semibold text-sm-muted">Margin in use</h3>
              <span class="text-xs font-bold tabular-nums">{{ margin ? `${margin.percent.toFixed(1)}%` : '—' }}</span>
            </div>
            <div
              class="mt-3 h-1.5 overflow-hidden rounded-full bg-white/[0.06]"
              role="progressbar"
              aria-label="Margin in use"
              :aria-valuenow="margin ? Math.round(margin.percent) : undefined"
              aria-valuemin="0"
              aria-valuemax="100"
            >
              <div
                class="h-full rounded-full"
                :class="!margin ? '' : margin.percent >= 80 ? 'bg-red-400' : margin.percent >= 50 ? 'bg-amber-400' : 'bg-sm-teal'"
                :style="{ width: `${margin ? Math.max(margin.percent, margin.used > 0 ? 2 : 0) : 0}%` }"
              />
            </div>
            <p class="mt-2 text-[11px] text-sm-muted tabular-nums">
              <template v-if="margin">{{ money(margin.used) }} of {{ money(margin.equity) }} equity</template>
              <template v-else>Waiting for {{ connected?.exchange_name || 'the exchange' }}</template>
            </p>
          </li>

          <!-- Connection details -->
          <li v-for="item in trading.exchanges" :key="`key-${item.id}`" class="px-6 py-5">
            <h3 class="text-xs font-semibold text-sm-muted">API key</h3>
            <dl class="mt-3 space-y-2.5 text-xs">
              <div class="flex justify-between gap-3">
                <dt class="text-sm-muted">Key ending</dt>
                <dd class="font-mono text-gray-300">{{ item.api_key_hint }}</dd>
              </div>
              <div v-if="summary?.account.account_type" class="flex justify-between gap-3">
                <dt class="text-sm-muted">Account</dt>
                <dd class="text-gray-300">{{ summary.account.account_type }}</dd>
              </div>
              <div class="flex justify-between gap-3">
                <dt class="text-sm-muted">Connected</dt>
                <dd class="text-gray-300">{{ shortDate(item.created_at) }}</dd>
              </div>
              <div class="flex justify-between gap-3">
                <dt class="text-sm-muted">Key validity</dt>
                <dd :class="item.expires_at && new Date(item.expires_at).getTime() - Date.now() < 7 * 86400000 ? 'text-amber-300 font-semibold' : 'text-gray-300'">
                  {{ keyExpiry(item) }}
                </dd>
              </div>
            </dl>
          </li>
        </ul>
        <div v-else class="flex-1 flex flex-col items-center justify-center px-6 py-10 text-center">
          <span class="grid place-items-center w-11 h-11 rounded-full border border-[#35423c] text-[#56615c]">
            <NavIcon name="exchanges" class="w-5 h-5" />
          </span>
          <p class="mt-4 text-sm font-semibold">No exchange connected</p>
          <p class="mt-1 text-xs text-sm-muted leading-relaxed max-w-[15rem]">
            Your exchange balance will appear here after connection.
          </p>
          <RouterLink v-if="setupKnown" :to="{ name: 'exchanges' }" class="mt-4 text-xs font-bold text-sm-teal hover:underline">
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
    <section class="panel overflow-hidden">
      <header class="flex flex-wrap items-center justify-between gap-3 px-6 py-4 border-b border-sm-line">
        <div>
          <h2 class="text-sm font-bold">Today's latest closed trades · UTC</h2>
          <p class="mt-1 text-xs text-sm-muted">Latest 5 closures since 00:00 UTC · Net P&amp;L in USDT</p>
        </div>
        <RouterLink :to="{ name: 'trades' }" class="text-xs font-bold text-sm-teal hover:underline">View all history</RouterLink>
      </header>
      <p v-if="recentError" role="alert" class="px-6 py-4 text-sm text-red-200">
        {{ recentError }}
        <button type="button" :disabled="recentLoading" class="ml-2 text-sm-teal hover:underline disabled:opacity-50 cursor-pointer" @click="refreshRecentTrades">Retry</button>
      </p>
      <TradeTable v-if="recentReport?.trades.length" :trades="recentReport.trades" />
      <p v-else-if="!recentError" class="px-6 py-6 text-center text-sm text-sm-muted" role="status">
        {{ recentLoading ? 'Loading recent trades…' : 'No closed trades today. Previous days are in History.' }}
      </p>
    </section>
  </div>
</template>
