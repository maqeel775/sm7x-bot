<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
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

let timer = null
onMounted(() => {
  refresh()
  timer = setInterval(refresh, 10000)
})
onBeforeUnmount(() => clearInterval(timer))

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
  if (!b || b.status === 'stopped') return 'Start the bot when you want it to begin trading with the rules on the right.'
  if (b.status === 'stopping') {
    return b.close_positions
      ? 'Closing open positions, then the bot stops.'
      : 'No new trades. Open positions finish by take-profit, stop-loss or the time limit, then the bot stops.'
  }
  return `Checking the market after every ${b.rules.candle_minutes || 1}-minute candle and trading when the rules match.`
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
const hasTarget = computed(() => (bot.value?.rules.min_trades_per_day || 0) > 0)
// Time left before the time limit closes it, or how long it has been open when there is no limit.
function timeLeft(trade) {
  const opened = new Date(trade.opened_at).getTime()
  const span = hasTimeLimit.value
    ? Math.max(0, opened + bot.value.rules.max_hold_minutes * 60000 - now.value)
    : Math.max(0, now.value - opened)
  const minutes = Math.round(span / 60000)
  return minutes >= 60 ? `${Math.floor(minutes / 60)}h ${minutes % 60}m` : `${minutes}m`
}

const rules = computed(() => {
  const r = bot.value?.rules
  if (!r) return []
  return [
    ['Daily reset', '00:00 UTC. Previous days remain in Trades → History. Open positions carry over.'],
    ['Pairs', `Top ${r.pairs} USDT perpetuals by 24h volume`],
    ['Signal', r.strategy === 'trend_pullback'
      ? `1h trend (EMA 50) + ${r.candle_minutes}m high-volume rejection of a 12-bar high or low`
      : `1h trend (EMA 50) + ${r.candle_minutes || 1}m EMA 9/21 cross, RSI and volume check`],
    ['Size', `Sized for ${r.risk_percent}% estimated equity loss at stop, including fees and ${r.risk_slippage_percent}% slippage allowance. Margin up to ${r.margin_percent}%, isolated, ${r.leverage}x`],
    [
      'Exits',
      r.exit_policy === 'risk_reward_v1'
        ? 'New testnet entries: fixed TP targets 1.5× estimated stop loss after modeled costs. Stop beyond the recent swing with ATR/percentage floors. Skip entries without target room.'
        : (r.trailing_profit
        ? `Trailing exit with an uncapped profit target; ${r.net_take_profit_percent}% net milestone; `
        : `Take profit targets ${r.net_take_profit_percent}% of position value after fees + ${r.exit_cost_buffer_percent}% cost allowance; `) +
        `stop ${r.stop_loss_atr}× ATR (at least ${r.min_stop_loss_percent ?? 0}%), ` +
        `triggered by ${r.trigger_price === 'MarkPrice' ? 'mark price' : r.trigger_price === 'IndexPrice' ? 'index price' : 'last price'}`,
    ],
    [
      'Trailing stop',
      r.exit_policy === 'risk_reward_v1'
        ? 'Starts after estimated net profit reaches one risk unit. Volatility-based distance; fixed TP stays active. Existing positions retain their saved rules.'
        : r.trailing_distance_percent > 0
        ? `After fees, cost allowance and ${r.trailing_lock_percent}% net are covered, follows the best price by ${r.trailing_distance_percent}% of entry price`
        : 'Off',
    ],
    ['Time limit', r.max_hold_minutes > 0 ? `${r.max_hold_minutes / 60} hours per position` : 'None: positions close by take-profit or stop'],
    ['Positions', `At most ${r.max_positions} open at once`],
    ...(r.min_trades_per_day > 0 ? [['Daily target', `${r.min_trades_per_day} trades (alert if fewer)`]] : []),
  ]
})
const levelClass = { info: 'text-gray-300', warning: 'text-amber-300', error: 'text-red-300' }
</script>

<template>
  <div class="grid lg:grid-cols-3 gap-5 items-start">
    <div class="lg:col-span-2 space-y-5">
      <!-- Status and controls -->
      <section class="panel">
        <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-5 p-6 lg:p-7">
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
            <p class="mt-2 text-sm text-sm-muted leading-relaxed max-w-md">{{ statusLine }}</p>
          </div>

          <div class="flex flex-col items-stretch sm:items-end gap-2 shrink-0">
            <RouterLink
              v-if="!trading.hasExchange"
              :to="{ name: 'exchanges' }"
              class="inline-flex items-center justify-center h-12 px-6 rounded-lg bg-sm-teal hover:bg-emerald-400 text-black text-sm font-extrabold transition-colors"
            >
              Connect an exchange
            </RouterLink>
            <button
              v-else-if="!bot || bot.status === 'stopped'"
              type="button"
              :disabled="busy || (bot && !bot.live_allowed)"
              class="h-12 px-6 rounded-lg bg-sm-teal hover:bg-emerald-400 text-black text-sm font-extrabold transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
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
                :class="confirmClose ? 'border-red-900/60 bg-red-900/25 text-red-200' : 'border-sm-line text-sm-muted hover:text-white'"
                @click="stopAndClose"
              >
                {{ confirmClose ? 'Confirm: close all positions now' : 'Stop and close positions now' }}
              </button>
            </template>
          </div>
        </div>

        <p v-if="bot && !bot.live_allowed" class="px-6 py-3 border-t border-sm-line text-xs font-semibold text-amber-300">
          Live trading is switched off on the server. The bot runs on Bybit testnet only until BOT_LIVE_TRADING=true is set.
        </p>
        <p v-if="actionError" role="alert" class="px-6 py-3 border-t border-red-900/50 bg-red-900/20 text-xs font-semibold text-red-200">
          {{ actionError }}
        </p>
        <p v-if="bot?.last_error && bot.status !== 'stopped'" role="alert" class="px-6 py-3 border-t border-sm-line text-xs font-semibold text-amber-300">
          {{ bot.last_error }}
        </p>
        <p v-if="bot?.status === 'running' && bot.last_scan" class="px-6 py-3 border-t border-sm-line text-xs text-sm-muted">
          Last scan {{ time(bot.last_scan.at) }}: {{ bot.last_scan.message }}
          <template v-if="bot.last_scan.signals.length"> ({{ bot.last_scan.signals.join(', ') }})</template>
        </p>
        <p v-if="workerQuiet" role="alert" class="px-6 py-3 border-t border-sm-line text-xs font-semibold text-amber-300">
          The bot worker does not seem to be running. Start it from the backend folder with: python -m app.bot
        </p>
        <p v-if="bot?.status === 'stopped' && trading.hasExchange" class="px-6 py-3 border-t border-sm-line text-xs text-sm-muted">
          Starting switches your Bybit account to isolated margin, so each position can lose at most its own margin.
        </p>
      </section>

      <!-- Today -->
      <section v-if="bot" class="panel" aria-label="Today">
        <dl class="grid grid-cols-3">
          <div class="px-6 py-5 border-r border-sm-line">
            <dt class="text-xs font-semibold text-sm-muted">Trades today</dt>
            <dd class="mt-2 text-2xl font-extrabold tabular-nums">
              {{ bot.today.trades }}<span v-if="hasTarget" class="text-base text-sm-muted"> / {{ bot.today.target }}</span>
            </dd>
          </div>
          <div class="px-6 py-5 border-r border-sm-line">
            <dt class="text-xs font-semibold text-sm-muted">Profit today</dt>
            <dd class="mt-2 text-2xl font-extrabold tabular-nums" :class="tone(bot.today.pnl)">{{ signed(bot.today.pnl) }}</dd>
          </div>
          <div class="px-6 py-5">
            <dt class="text-xs font-semibold text-sm-muted">Open positions</dt>
            <dd class="mt-2 text-2xl font-extrabold tabular-nums">
              {{ bot.open_trades.length }}<span class="text-base text-sm-muted"> / {{ bot.rules.max_positions }}</span>
            </dd>
          </div>
        </dl>
      </section>

      <!-- Open positions -->
      <section v-if="bot && bot.open_trades.length" class="panel overflow-hidden">
        <header class="px-6 py-4 border-b border-sm-line">
          <h2 class="text-sm font-bold">Open positions</h2>
        </header>
        <div class="overflow-x-auto">
          <table class="w-full text-sm tabular-nums">
            <thead class="text-xs text-sm-muted">
              <tr class="text-left">
                <th class="px-6 py-3 font-semibold">Pair</th>
                <th class="px-3 py-3 font-semibold text-right">Entry</th>
                <th class="px-3 py-3 font-semibold text-right">Take profit</th>
                <th class="px-3 py-3 font-semibold text-right">Stop</th>
                <th class="px-3 py-3 font-semibold text-right">Margin</th>
                <th class="px-6 py-3 font-semibold text-right">{{ hasTimeLimit ? 'Time left' : 'Open for' }}</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-sm-line border-t border-sm-line">
              <tr v-for="trade in bot.open_trades" :key="trade.id">
                <td class="px-6 py-3 font-semibold whitespace-nowrap">
                  {{ trade.symbol }}
                  <span class="ml-2 text-xs font-bold" :class="trade.side === 'Buy' ? 'text-sm-teal' : 'text-red-300'">
                    {{ trade.side === 'Buy' ? 'Long' : 'Short' }} {{ trade.leverage }}x
                  </span>
                  <span v-if="trade.status === 'closing'" class="ml-2 text-xs text-amber-300">closing</span>
                </td>
                <td class="px-3 py-3 text-right">{{ price(trade.entry_price) }}</td>
                <td class="px-3 py-3 text-right text-sm-teal">
                  {{ trade.floating_tp ? 'Trailing exit' : price(trade.take_profit) }}
                  <span v-if="trade.floating_tp" class="block text-xs text-sm-muted">Milestone {{ price(trade.profit_milestone) }}</span>
                </td>
                <td class="px-3 py-3 text-right text-red-300">{{ price(trade.stop_loss) }}
                  <span v-if="trade.trailing" class="block mt-1 text-xs text-sm-muted">
                    Trail starts {{ price(trade.trailing.active_price) }} · gap {{ price(trade.trailing.distance) }}
                  </span>
                </td>
                <td class="px-3 py-3 text-right">{{ usd.format(trade.margin) }}
                  <span v-if="trade.risk" class="block text-xs text-sm-muted">Est. stop loss {{ usd.format(trade.risk.estimated_loss_usdt) }}</span>
                </td>
                <td class="px-6 py-3 text-right">{{ timeLeft(trade) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- Activity -->
      <section v-if="bot" class="panel">
        <header class="flex items-center justify-between px-6 py-4 border-b border-sm-line">
          <h2 class="text-sm font-bold">Activity</h2>
          <RouterLink :to="{ name: 'trades' }" class="text-xs font-bold text-sm-teal hover:underline">All trades</RouterLink>
        </header>
        <ul v-if="bot.events.length" class="divide-y divide-sm-line">
          <li v-for="event in bot.events" :key="event.id" class="flex items-start gap-4 px-6 py-3 text-sm">
            <span class="w-24 shrink-0 text-xs text-sm-muted tabular-nums pt-0.5">{{ dateTime(event.created_at) }}</span>
            <span :class="levelClass[event.level] || 'text-gray-300'">{{ event.message }}</span>
          </li>
        </ul>
        <p v-else class="px-6 py-10 text-center text-sm text-sm-muted">Nothing yet. Activity appears here once the bot starts.</p>
      </section>
    </div>

    <aside class="space-y-5">
      <!-- Rules -->
      <section class="panel">
        <header class="px-6 py-4 border-b border-sm-line">
          <h2 class="text-sm font-bold">Rules</h2>
        </header>
        <dl class="p-6 space-y-3 text-sm">
          <div v-for="[label, value] in rules" :key="label">
            <dt class="text-xs font-semibold text-sm-muted">{{ label }}</dt>
            <dd class="mt-0.5">{{ value }}</dd>
          </div>
        </dl>
        <p class="px-6 py-4 border-t border-sm-line text-xs text-sm-muted leading-relaxed">
          Fixed and trailing stops are held by Bybit and work while the bot is offline.
          <template v-if="bot?.rules?.exit_policy === 'risk_reward_v1'">New entries keep a fixed TP alongside delayed trailing. Experimental testnet rules do not guarantee profit.</template>
          <template v-else>Trailing profit releases the fixed TP after the exchange accepts the trail.</template>
        </p>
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
              Not set up on the server yet: TELEGRAM_BOT_TOKEN is empty in backend/.env.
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
    </aside>
  </div>
</template>
