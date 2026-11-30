<script setup>
import { useVisiblePolling } from '@/services/useVisiblePolling'
import { useLiveUnrealised } from '@/services/useLiveUnrealised'
import { computed, ref } from 'vue'
import { useTradingStore } from '@/stores/trading'
import NavIcon from '@/components/app/NavIcon.vue'

const trading = useTradingStore()
const bot = computed(() => trading.bot)
const busy = ref(false)
const actionError = ref('')
const confirmClose = ref(false)
const now = ref(Date.now())

const readError = (error) => (error.data?.detail ? error.message : 'Cannot reach the server. Is the backend running?')

async function refresh() {
  try {
    await trading.loadBot()
  } catch {
    // keep showing the last known state
  }
  now.value = Date.now()
}

useVisiblePolling(refresh, 10000)

// Live unrealised P&L comes from the exchange summary (the same figures as Overview).
const unrealised = useLiveUnrealised()

async function act(fn) {
  busy.value = true
  actionError.value = ''
  try {
    await fn()
  } catch (error) {
    actionError.value = readError(error)
  } finally {
    busy.value = false
    confirmClose.value = false
  }
}
const start = () => act(() => trading.startBot())
const stop = () => act(() => trading.stopBot(false))
function stopAndClose() {
  if (!confirmClose.value) {
    confirmClose.value = true
    return
  }
  act(() => trading.stopBot(true))
}

// ---- Telegram
const telegramMessage = ref('')
async function linkTelegram() {
  telegramMessage.value = ''
  try {
    const { url } = await trading.linkTelegram()
    window.open(url, '_blank', 'noopener')
    telegramMessage.value = 'Telegram opened in a new tab. Press Start there; this page shows "Linked" within a few seconds.'
  } catch (error) {
    telegramMessage.value = readError(error)
  }
}
async function unlinkTelegram() {
  telegramMessage.value = ''
  try {
    await trading.unlinkTelegram()
  } catch (error) {
    telegramMessage.value = readError(error)
  }
}

// ---- display helpers
const statusText = computed(() => ({ running: 'Running', stopping: 'Stopping', stopped: 'Stopped' })[bot.value?.status] || 'Stopped')
const statusLine = computed(() => {
  const b = bot.value
  if (!trading.hasExchange) return 'The bot needs a connected exchange before it can start.'
  if (!b || b.status === 'stopped') return 'Start automated trading when you are ready.'
  if (b.status === 'stopping') {
    return b.close_positions
      ? 'Closing open positions, then the bot stops.'
      : 'No new trades. Open positions finish by take-profit, stop-loss or the time limit, then the bot stops.'
  }
  return 'Monitoring the market and managing your open positions.'
})
// The worker scans after every candle; nothing for 12 minutes means it is not running.
const workerQuiet = computed(() => {
  const b = bot.value
  if (!b || b.status !== 'running') return false
  if (!b.last_scan_at) return Date.now() - new Date(b.started_at).getTime() > 12 * 60000
  return now.value - new Date(b.last_scan_at).getTime() > 12 * 60000
})

const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' })
const signed = (v) => (v > 0 ? '+' : '') + usd.format(v)
const tone = (v) => (v > 0 ? 'text-sm-teal' : v < 0 ? 'text-red-300' : 'text-white')
const price = (v) => (v === null || v === undefined ? '—' : Number(v).toLocaleString(undefined, { maximumFractionDigits: 8 }))
const time = (v) => new Date(v).toLocaleTimeString([], { timeZone: 'UTC', hour: '2-digit', minute: '2-digit' }) + ' UTC'
const dateTime = (v) =>
  new Date(v).toLocaleString([], { timeZone: 'UTC', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) + ' UTC'
const hasTimeLimit = computed(() => (bot.value?.rules.max_hold_minutes || 0) > 0)
// Trend positions have no time limit: show how long they have been open instead.
function openFor(trade) {
  const minutes = Math.round(Math.max(0, now.value - new Date(trade.opened_at).getTime()) / 60000)
  const hours = Math.floor(minutes / 60)
  return hours >= 24 ? `${Math.floor(hours / 24)}d ${hours % 24}h` : hours ? `${hours}h ${minutes % 60}m` : `${minutes}m`
}
// Time left before the time limit closes it, or how long it has been open when there is no limit.
function timeLeft(trade) {
  const opened = new Date(trade.opened_at).getTime()
  const span = hasTimeLimit.value
    ? Math.max(0, opened + bot.value.rules.max_hold_minutes * 60000 - now.value)
    : Math.max(0, now.value - opened)
  const minutes = Math.round(span / 60000)
  return minutes >= 60 ? `${Math.floor(minutes / 60)}h ${minutes % 60}m` : `${minutes}m`
}

const levelClass = { info: 'text-gray-300', warning: 'text-amber-300', error: 'text-red-300' }

// ---- Bot activity: shows that the bot is at work, without how it decides.
const reviews = computed(() => bot.value?.activity?.reviews || [])
const lastReview = computed(() => reviews.value[0] || null)
const reviewResult = (r) => (r.new_trades ? `${r.new_trades} new ${r.new_trades === 1 ? 'trade' : 'trades'} opened` : 'No new trade')
const monitoredText = computed(() => {
  const at = bot.value?.last_scan_at
  if (!at) return 'Starting'
  const minutes = Math.floor(Math.max(0, now.value - new Date(at).getTime()) / 60000)
  return minutes < 1 ? 'Active · just now' : `Active · ${minutes} min ago`
})
const nextIn = computed(() => {
  const at = bot.value?.activity?.next_review_at
  if (!at) return '—'
  const minutes = Math.max(0, Math.ceil((new Date(at).getTime() - now.value) / 60000))
  return minutes >= 60 ? `${Math.floor(minutes / 60)}h ${minutes % 60}m` : `${minutes}m`
})
</script>

<template>
  <div class="space-y-5">
      <!-- Status and controls -->
      <section class="panel">
        <div class="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-5 p-5 sm:p-6">
          <div>
            <p class="flex items-center gap-2 text-xs font-semibold text-sm-muted">
              <span
                class="w-2 h-2 rounded-full"
                :class="bot?.status === 'running' ? 'bg-sm-teal' : bot?.status === 'stopping' ? 'bg-amber-400' : 'bg-[#56615c]'"
              ></span>
              Status
              <span
                v-if="bot && bot.network !== 'main site'"
                class="px-2 py-0.5 rounded-full border border-amber-400/40 bg-amber-400/10 text-[11px] font-semibold text-amber-300 capitalize"
              >
                {{ bot.network }}
              </span>
            </p>
            <h2 class="mt-2 text-2xl font-extrabold tracking-tight">{{ statusText }}</h2>
            <p class="mt-2 text-sm text-sm-muted leading-relaxed max-w-xl">{{ statusLine }}</p>
          </div>

          <div class="flex flex-wrap items-center gap-2 shrink-0">
            <RouterLink
              v-if="!trading.hasExchange"
              :to="{ name: 'exchanges' }"
              class="inline-flex items-center justify-center h-12 px-6 rounded-lg bg-sm-teal hover:bg-teal-300 text-black text-sm font-extrabold transition-colors"
            >
              Connect an exchange
            </RouterLink>
            <button
              v-else-if="!bot || bot.status === 'stopped'"
              type="button"
              :disabled="busy || (bot && !bot.live_allowed)"
              class="h-12 px-6 rounded-lg bg-sm-teal hover:bg-teal-300 text-black text-sm font-extrabold transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
              @click="start"
            >
              {{ busy ? 'Starting' : 'Start bot' }}
            </button>
            <template v-else>
              <button
                v-if="bot.status === 'running'"
                type="button"
                :disabled="busy"
                class="h-11 px-5 rounded-lg border border-sm-line text-sm font-semibold hover:border-[#35423c] transition-colors cursor-pointer disabled:opacity-60"
                @click="stop"
              >
                Stop bot
              </button>
              <button
                v-if="!bot.close_positions"
                type="button"
                :disabled="busy"
                class="h-11 px-5 rounded-lg border text-sm font-semibold transition-colors cursor-pointer disabled:opacity-60"
                :class="confirmClose ? 'border-red-900/60 bg-red-900/25 text-red-200' : 'border-red-400/20 text-red-300 hover:bg-red-400/10'"
                @click="stopAndClose"
              >
                {{ confirmClose ? 'Confirm: close all positions now' : 'Stop & close positions' }}
              </button>
            </template>
          </div>
        </div>

        <p v-if="bot && !bot.live_allowed" class="px-6 py-3 border-t border-sm-line text-xs font-semibold text-amber-300">
          Live trading is unavailable. Connect a demo trading account to use simulated funds.
        </p>
        <p v-if="actionError" role="alert" class="px-6 py-3 border-t border-red-900/50 bg-red-900/20 text-xs font-semibold text-red-200">
          {{ actionError }}
        </p>
        <p v-if="bot?.last_error && bot.status !== 'stopped'" role="alert" class="px-6 py-3 border-t border-sm-line text-xs font-semibold text-amber-300">
          {{ bot.last_error }}
        </p>
        <p v-if="bot?.status === 'running' && bot.last_scan_at" class="px-6 py-3 border-t border-sm-line text-xs text-sm-muted">
          Last update {{ time(bot.last_scan_at) }}
        </p>
        <p v-if="workerQuiet" role="alert" class="px-6 py-3 border-t border-sm-line text-xs font-semibold text-amber-300">
          Status updates are delayed. Check back shortly.
        </p>
        <p v-if="bot?.status === 'stopped' && trading.hasExchange" class="px-6 py-3 border-t border-sm-line text-xs text-sm-muted">
          Starting enables automated trading on your connected exchange account using {{ bot?.rules?.margin_mode || 'isolated' }} margin.
        </p>
      </section>

      <!-- Today -->
      <section v-if="bot" aria-label="Today in UTC" class="grid sm:grid-cols-3 gap-3">
        <div class="panel p-5">
          <p class="text-xs font-semibold text-sm-muted">Trades today</p>
          <p class="mt-2 text-3xl font-extrabold tabular-nums">{{ bot.today.trades }}</p>
          <p class="mt-2 text-xs text-sm-muted">Entries since 00:00 UTC</p>
        </div>
        <div class="panel p-5">
          <p class="text-xs font-semibold text-sm-muted">Net P&amp;L today</p>
          <p class="mt-2 text-3xl font-extrabold tabular-nums" :class="tone(bot.today.pnl)">{{ signed(bot.today.pnl) }}</p>
          <p class="mt-2 text-xs text-sm-muted">Realized on closed trades · UTC</p>
        </div>
        <div class="panel p-5">
          <p class="text-xs font-semibold text-sm-muted">Open positions</p>
          <p class="mt-2 text-3xl font-extrabold tabular-nums">{{ bot.open_trades.length }}</p>
          <p class="mt-2 text-xs text-sm-muted">Currently managed by the bot</p>
        </div>
      </section>

      <!-- Bot activity -->
      <section v-if="bot && bot.status !== 'stopped' && bot.activity" class="panel overflow-hidden" aria-label="Bot activity">
        <header class="flex flex-wrap items-center justify-between gap-3 px-5 py-4 border-b border-sm-line">
          <div class="flex items-center gap-3">
            <h2 class="text-sm font-bold">Bot activity</h2>
            <span class="flex items-center gap-1.5 rounded-md bg-sm-teal/10 px-2 py-1 text-[11px] font-bold text-sm-teal">
              <span class="w-1.5 h-1.5 rounded-full bg-sm-teal animate-pulse"></span>Live
            </span>
          </div>
          <span class="text-xs text-sm-muted">Times in UTC</span>
        </header>
        <div class="grid sm:grid-cols-3 divide-y sm:divide-y-0 sm:divide-x divide-sm-line">
          <div class="p-5">
            <p class="text-xs font-semibold text-sm-muted">Position monitoring</p>
            <p class="mt-2 text-lg font-bold">{{ monitoredText }}</p>
            <p class="mt-1 text-xs text-sm-muted">Open positions are checked around the clock.</p>
          </div>
          <div class="p-5">
            <p class="text-xs font-semibold text-sm-muted">Last market review</p>
            <p class="mt-2 text-lg font-bold">{{ lastReview ? time(lastReview.at) : 'Waiting' }}</p>
            <p class="mt-1 text-xs text-sm-muted">
              <template v-if="lastReview">{{ lastReview.markets }} markets reviewed · {{ reviewResult(lastReview) }}</template>
              <template v-else>The first review runs shortly.</template>
            </p>
          </div>
          <div class="p-5">
            <p class="text-xs font-semibold text-sm-muted">Next market review</p>
            <p class="mt-2 text-lg font-bold tabular-nums">in {{ nextIn }}</p>
            <p class="mt-1 text-xs text-sm-muted">At {{ time(bot.activity.next_review_at) }}</p>
          </div>
        </div>
        <ol v-if="reviews.length > 1" class="border-t border-sm-line divide-y divide-sm-line" aria-label="Recent market reviews">
          <li v-for="r in reviews.slice(1)" :key="r.at" class="flex flex-wrap items-center gap-x-4 gap-y-1 px-5 py-2.5 text-xs">
            <span class="w-40 shrink-0 whitespace-nowrap text-sm-muted tabular-nums">{{ dateTime(r.at) }}</span>
            <span class="text-gray-300">{{ r.markets }} markets reviewed</span>
            <span class="ml-auto font-semibold" :class="r.new_trades ? 'text-sm-teal' : 'text-sm-muted'">{{ reviewResult(r) }}</span>
          </li>
        </ol>
      </section>

      <!-- Open positions -->
      <section v-if="bot" class="panel overflow-hidden">
        <header class="flex flex-wrap items-center justify-between gap-3 px-5 py-4 border-b border-sm-line">
          <div class="flex items-center gap-3">
            <h2 class="text-sm font-bold">Open positions</h2>
            <span class="rounded-md bg-sm-teal/10 px-2 py-1 text-xs font-bold text-sm-teal tabular-nums">{{ bot.open_trades.length }}</span>
          </div>
          <span class="text-xs text-sm-muted">Times in UTC · Refreshes every 10s</span>
        </header>
        <div v-if="bot.open_trades.length" class="overflow-x-auto" tabindex="0" role="region" aria-label="Open positions table">
          <table class="w-full min-w-[980px] text-sm tabular-nums">
            <thead class="bg-white/[0.025] text-[11px] uppercase tracking-wider text-sm-muted">
              <tr class="text-right">
                <th scope="col" class="px-5 py-3 text-left font-semibold">Position</th>
                <th scope="col" class="px-4 py-3 font-semibold">Entry price</th>
                <th scope="col" class="px-4 py-3 font-semibold whitespace-nowrap">Take profit</th>
                <th scope="col" class="px-4 py-3 font-semibold whitespace-nowrap">Stop loss</th>
                <th scope="col" class="px-4 py-3 font-semibold whitespace-nowrap">Trailing / breakeven</th>
                <th scope="col" class="px-4 py-3 font-semibold">Margin</th>
                <th scope="col" class="px-5 py-3 font-semibold whitespace-nowrap">Unr. PnL</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-sm-line">
              <tr v-for="trade in bot.open_trades" :key="trade.id" class="hover:bg-white/[0.025] transition-colors">
                <th scope="row" class="px-5 py-5 text-left font-normal whitespace-nowrap">
                  <p class="font-bold text-white">{{ trade.symbol }}</p>
                  <div class="mt-2 flex items-center gap-2 text-[11px]">
                    <span class="rounded px-2 py-0.5 font-bold" :class="trade.side === 'Buy' ? 'bg-sm-teal/10 text-sm-teal' : 'bg-red-400/10 text-red-300'">{{ trade.side === 'Buy' ? 'Long' : 'Short' }} · {{ trade.leverage }}×</span>
                    <span v-if="trade.strategy === 'trend'" class="px-1.5 py-0.5 rounded text-[10px] font-bold bg-violet-400/10 text-violet-300">Trend 4h</span><span v-if="trade.strategy === 'donchian'" class="px-1.5 py-0.5 rounded text-[10px] font-bold bg-sky-400/10 text-sky-300">Breakout 4h</span>
                    <span v-if="trade.status === 'closing'" class="text-amber-300">Closing</span>
                  </div>
                  <p class="mt-2 text-[11px] text-sm-muted">{{ dateTime(trade.opened_at) }}</p>
                </th>
                <td class="px-4 py-5 text-right whitespace-nowrap">
                  <p class="font-medium">{{ price(trade.entry_price) }}</p>
                  <p class="mt-2 text-[11px] text-sm-muted">Qty {{ price(trade.qty) }}</p>
                </td>
                <td class="px-4 py-5 text-right whitespace-nowrap">
                  <p class="font-semibold text-sm-teal">{{ trade.strategy === 'trend' || trade.strategy === 'donchian' ? 'Trend exit' : trade.floating_tp ? 'Trailing exit' : price(trade.take_profit) }}</p>
                  <p v-if="trade.floating_tp" class="mt-2 text-[11px] text-sm-muted">Milestone {{ price(trade.profit_milestone) }}</p>
                </td>
                <td class="px-4 py-5 text-right whitespace-nowrap font-semibold text-red-300">{{ price(trade.stop_loss) }}</td>
                <td class="px-4 py-5 text-right whitespace-nowrap">
                  <template v-if="trade.breakeven">
                    <p class="font-medium" :class="trade.breakeven.armed ? 'text-sm-teal' : ''">{{ trade.breakeven.armed ? 'Armed' : price(trade.breakeven.trigger) }}</p>
                    <p class="mt-2 text-[11px] text-sm-muted">{{ trade.breakeven.armed ? 'Closes at' : 'Breakeven at +1R · exit' }} {{ price(trade.breakeven.level) }}</p>
                    <p v-if="trade.breakeven.half_done" class="mt-1 text-[11px] font-semibold text-sm-teal">Half booked<template v-if="trade.booked_pnl != null"> {{ trade.booked_pnl > 0 ? '+' : '' }}{{ Number(trade.booked_pnl).toFixed(2) }} USDT</template></p>
                  </template>
                  <template v-else-if="trade.trailing">
                    <p class="font-medium">{{ trade.trailing.immediate ? 'Active' : price(trade.trailing.active_price) }}</p>
                    <p class="mt-2 text-[11px] text-sm-muted">{{ trade.trailing.immediate ? 'Gap' : 'Activation · Gap' }} {{ price(trade.trailing.distance) }}</p>
                  </template>
                  <span v-else class="text-sm-muted">—</span>
                </td>
                <td class="px-4 py-5 text-right whitespace-nowrap">
                  <p class="font-medium">{{ usd.format(trade.margin) }}</p>
                  <p v-if="trade.risk" class="mt-2 text-[11px] text-sm-muted">Est. risk {{ usd.format(trade.risk.estimated_loss_usdt) }}</p>
                </td>
                <td class="px-5 py-5 text-right whitespace-nowrap">
                  <p class="font-bold" :class="unrealised(trade) == null ? 'text-sm-muted' : tone(unrealised(trade))">{{ unrealised(trade) == null ? '—' : signed(unrealised(trade)) }}</p>
                  <p class="mt-2 text-[11px] text-sm-muted">{{ trade.strategy === 'trend' || trade.strategy === 'donchian' || !hasTimeLimit ? `Open ${openFor(trade)}` : `${timeLeft(trade)} left` }}</p>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="px-5 py-10 text-center">
          <p class="text-sm font-semibold">No open positions</p>
          <p class="mt-1 text-xs text-sm-muted">New bot positions will appear here.</p>
        </div>
      </section>

      <div class="grid xl:grid-cols-3 gap-5 items-start">
      <!-- Activity -->
      <section v-if="bot" class="panel xl:col-span-2 overflow-hidden">
        <header class="flex items-center justify-between px-6 py-4 border-b border-sm-line">
          <h2 class="text-sm font-bold">Activity</h2>
          <RouterLink :to="{ name: 'trades' }" class="text-xs font-bold text-sm-teal hover:underline">All trades</RouterLink>
        </header>
        <ul v-if="bot.events.length" class="divide-y divide-sm-line max-h-[400px] overflow-y-auto">
          <li v-for="event in bot.events" :key="event.id" class="flex flex-col sm:flex-row sm:items-start gap-1 sm:gap-4 px-5 py-3 text-xs leading-relaxed">
            <span class="sm:w-36 shrink-0 text-[11px] text-sm-muted tabular-nums pt-0.5">{{ dateTime(event.created_at) }}</span>
            <span :class="levelClass[event.level] || 'text-gray-300'">{{ event.message }}</span>
          </li>
        </ul>
        <p v-else class="px-6 py-10 text-center text-sm text-sm-muted">Nothing yet. Activity appears here once the bot starts.</p>
      </section>
      <!-- Telegram -->
      <section class="panel">
        <header class="px-6 py-4 border-b border-sm-line">
          <h2 class="text-sm font-bold">Telegram alerts</h2>
        </header>
        <div class="p-6 space-y-4 text-sm">
          <p class="text-sm-muted leading-relaxed">A message for every trade opened and closed: pair, price and profit or loss, plus a daily summary.</p>
          <template v-if="bot && !bot.telegram.configured">
            <p class="text-xs text-amber-300 leading-relaxed">
              Telegram alerts are not available yet.
            </p>
          </template>
          <template v-else-if="bot && bot.telegram.linked">
            <p class="flex items-center gap-2 font-semibold">
              <NavIcon name="check" class="w-4 h-4 text-sm-teal" />
              Linked<template v-if="bot.telegram.username"> to @{{ bot.telegram.username }}</template>
            </p>
            <button type="button" class="text-xs font-semibold text-sm-muted hover:text-white cursor-pointer" @click="unlinkTelegram">
              Turn off Telegram alerts
            </button>
          </template>
          <button
            v-else-if="bot"
            type="button"
            class="w-full h-10 rounded-lg border border-sm-teal/40 text-xs font-bold text-sm-teal hover:bg-sm-teal/10 transition-colors cursor-pointer"
            @click="linkTelegram"
          >
            Link Telegram
          </button>
          <p v-if="telegramMessage" class="text-xs text-sm-muted leading-relaxed">{{ telegramMessage }}</p>
        </div>
      </section>
      </div>
  </div>
</template>
