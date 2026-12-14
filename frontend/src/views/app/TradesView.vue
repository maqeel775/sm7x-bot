<script setup>
import { useVisiblePolling } from '@/services/useVisiblePolling'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useTradingStore } from '@/stores/trading'
import TradeTable from '@/components/app/TradeTable.vue'
import { useLiveUnrealised } from '@/services/useLiveUnrealised'

const trading = useTradingStore()
const unrealised = useLiveUnrealised()
const report = ref(null)
const openTrades = ref(null)
const mode = ref('today')
const historyPeriod = ref('yesterday')
const dateFrom = ref('')
const dateTo = ref('')
const draftFrom = ref('')
const draftTo = ref('')
const dateError = ref('')
const page = ref(0)
const loading = ref(false)
const error = ref('')
const today = ref(new Date().toISOString().slice(0, 10))
const period = computed(() => mode.value === 'today' ? 'today' : historyPeriod.value)
const presets = [['yesterday', 'Yesterday'], ['week', 'Current week'], ['last_week', 'Last week'], ['last_month', 'Last month'], ['custom', 'Custom dates']]
const periodLabel = computed(() => period.value === 'today' ? 'Today' : presets.find(([key]) => key === period.value)?.[1])
let requestId = 0
let active = true
let midnightTimer

async function refresh() {
  if (period.value === 'custom' && (!dateFrom.value || !dateTo.value)) return
  const id = ++requestId
  loading.value = true
  try {
    const next = await trading.loadTradeReport(period.value, dateFrom.value, dateTo.value, page.value * 25)
    if (!active || id !== requestId) return
    today.value = next.today
    if (period.value !== 'custom' && report.value && page.value &&
        (next.stats.date_from !== report.value.stats.date_from || next.stats.date_to !== report.value.stats.date_to)) {
      page.value = 0
      return
    }
    report.value = next
    openTrades.value = next.open_trades
    error.value = ''
  } catch (err) {
    if (active && id === requestId) error.value = err.data?.detail ? err.message : 'Could not load trades. Please retry.'
  } finally {
    if (active && id === requestId) loading.value = false
  }
}
watch([period, dateFrom, dateTo, page], (next, previous) => {
  if (previous && next.slice(0, 3).some((value, index) => value !== previous[index])) report.value = null
  if (!document.hidden) refresh()
})
useVisiblePolling(refresh, 15000)
function scheduleMidnight() {
  const now = new Date()
  const next = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1)
  midnightTimer = setTimeout(() => {
    if (page.value && period.value !== 'custom') page.value = 0
    else if (!document.hidden) refresh()
    scheduleMidnight()
  }, next - now.getTime() + 100)
}
scheduleMidnight()
onBeforeUnmount(() => { active = false; clearTimeout(midnightTimer) })

function chooseMode(value) { page.value = 0; mode.value = value; dateError.value = '' }
function choosePeriod(value) {
  if (value === 'custom' && !dateFrom.value) {
    dateFrom.value = report.value?.stats.date_from || today.value
    dateTo.value = report.value?.stats.date_to || today.value
  }
  draftFrom.value = dateFrom.value
  draftTo.value = dateTo.value
  page.value = 0
  historyPeriod.value = value
  dateError.value = ''
}
// Each date can be picked freely in any order; the other one follows so the range stays valid.
function fromChanged() { if (draftFrom.value && draftTo.value && draftFrom.value > draftTo.value) draftTo.value = draftFrom.value }
function toChanged() { if (draftFrom.value && draftTo.value && draftTo.value < draftFrom.value) draftFrom.value = draftTo.value }
function applyDates() {
  if (!draftFrom.value || !draftTo.value || draftFrom.value > draftTo.value || draftTo.value > today.value) {
    dateError.value = 'Choose a valid date range ending on or before today (UTC).'
    return
  }
  dateError.value = ''
  page.value = 0
  dateFrom.value = draftFrom.value
  dateTo.value = draftTo.value
}
const stats = computed(() => report.value?.stats)
const shortDate = (v) => new Date(`${v}T00:00:00Z`).toLocaleDateString('en-GB', { timeZone: 'UTC', day: 'numeric', month: 'short', year: 'numeric' })
const rangeLabel = computed(() => !stats.value ? '' : stats.value.date_from === stats.value.date_to
  ? shortDate(stats.value.date_from) : `${shortDate(stats.value.date_from)} – ${shortDate(stats.value.date_to)}`)
const signed = (v) => `${v > 0 ? '+' : ''}${Number(v || 0).toFixed(2)}`
const tone = (v) => v > 0 ? 'text-sm-teal' : v < 0 ? 'text-red-300' : 'text-white'
const cards = computed(() => !stats.value ? [] : [
  { label: 'Net P&L', value: signed(stats.value.pnl), unit: 'USDT', tone: tone(stats.value.pnl) },
  { label: 'Winning P&L', value: signed(stats.value.profit), unit: 'USDT', tone: 'text-sm-teal' },
  { label: 'Losing P&L', value: signed(stats.value.loss), unit: 'USDT', tone: 'text-red-300' },
  { label: 'Closed trades', value: stats.value.closed, note: `${stats.value.wins} wins · ${stats.value.losses} losses` },
  { label: 'Win rate', value: stats.value.win_rate == null ? '—' : `${stats.value.win_rate}%` },
  { label: 'Entries', value: stats.value.trades, note: 'Opened in this period' },
])
</script>

<template>
  <div class="space-y-5">
    <section class="panel overflow-hidden">
      <header class="flex flex-wrap items-center justify-between gap-3 px-5 py-4 border-b border-sm-line">
        <div class="flex items-center gap-3">
          <h2 class="text-sm font-bold">Open positions</h2>
          <span v-if="openTrades" class="rounded-md bg-sm-teal/10 px-2 py-1 text-xs font-bold text-sm-teal">{{ openTrades.length }}</span>
        </div>
        <RouterLink :to="{ name: 'bot' }" class="text-xs font-bold text-sm-teal hover:underline">Manage bot</RouterLink>
      </header>
      <TradeTable v-if="openTrades?.length" :trades="openTrades" open-positions :unrealised="unrealised" />
      <p v-else class="px-5 py-6 text-sm text-sm-muted">{{ !openTrades ? 'Loading positions…' : 'No open bot positions.' }}</p>
    </section>

    <section class="panel overflow-hidden" :aria-busy="loading">
      <header class="flex flex-wrap items-center justify-between gap-3 px-5 py-4 border-b border-sm-line">
        <div class="flex rounded-lg bg-black/40 p-1 border border-sm-line" aria-label="Trade period">
          <button v-for="tab in [['today', 'Today'], ['history', 'History']]" :key="tab[0]" type="button" :aria-pressed="mode === tab[0]" class="px-5 py-2 rounded-md text-sm font-bold cursor-pointer transition-colors" :class="mode === tab[0] ? 'bg-sm-teal/15 text-sm-teal' : 'text-sm-muted hover:text-white'" @click="chooseMode(tab[0])">{{ tab[1] }}</button>
        </div>
        <div class="flex items-center gap-4">
          <span class="text-[11px] font-semibold text-sm-muted">UTC</span>
          <button type="button" :disabled="loading" class="text-xs font-bold text-sm-teal disabled:opacity-50 cursor-pointer" @click="refresh">{{ loading ? 'Updating…' : 'Refresh' }}</button>
        </div>
      </header>

      <div v-if="mode === 'history'" class="px-5 py-4 border-b border-sm-line space-y-4">
        <div class="flex flex-wrap gap-2" aria-label="History range">
          <button v-for="[value, label] in presets" :key="value" type="button" :aria-pressed="historyPeriod === value" class="rounded-lg px-4 py-2 text-xs font-semibold border cursor-pointer transition-colors" :class="historyPeriod === value ? 'border-sm-teal/50 bg-sm-teal/10 text-sm-teal' : 'border-sm-line text-sm-muted hover:text-white'" @click="choosePeriod(value)">{{ label }}</button>
        </div>
        <form v-if="historyPeriod === 'custom'" class="flex flex-wrap items-end gap-3" @submit.prevent="applyDates">
          <label class="text-xs text-sm-muted">From<input v-model="draftFrom" required type="date" min="2024-01-01" :max="today" @change="fromChanged" class="block mt-1.5 bg-black/40 border border-sm-line rounded-lg px-3 py-2 text-white [color-scheme:dark]" /></label>
          <label class="text-xs text-sm-muted">To<input v-model="draftTo" required type="date" min="2024-01-01" :max="today" @change="toChanged" class="block mt-1.5 bg-black/40 border border-sm-line rounded-lg px-3 py-2 text-white [color-scheme:dark]" /></label>
          <button type="submit" class="h-9 px-4 rounded-lg bg-sm-teal text-black text-xs font-bold cursor-pointer">Apply dates</button>
          <p v-if="dateError" role="alert" class="w-full text-xs text-red-300">{{ dateError }}</p>
        </form>
        <p v-if="historyPeriod === 'week'" class="text-xs text-sm-muted">Monday through today, including today's closed trades.</p>
        <p v-else-if="historyPeriod === 'last_week'" class="text-xs text-sm-muted">The previous week, Monday through Sunday.</p>
        <p v-else-if="historyPeriod === 'last_month'" class="text-xs text-sm-muted">The previous calendar month.</p>
      </div>

      <p v-if="error" role="alert" class="px-5 py-4 text-sm text-red-200">{{ error }}</p>
      <div class="px-5 py-5" :class="loading && report ? 'opacity-50' : ''">
        <div class="flex flex-wrap items-baseline justify-between gap-2 mb-4">
          <h2 class="text-sm font-bold">{{ periodLabel }} performance</h2>
          <p v-if="stats" class="text-xs text-sm-muted">{{ rangeLabel }} · UTC</p>
        </div>
        <dl v-if="stats" class="grid grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-3">
          <div v-for="card in cards" :key="card.label" class="rounded-lg border border-sm-line bg-white/[0.015] p-4 min-w-0">
            <dt class="text-[11px] font-semibold text-sm-muted">{{ card.label }}</dt>
            <dd class="mt-2 text-lg sm:text-xl font-extrabold tabular-nums [overflow-wrap:anywhere]" :class="card.tone || 'text-white'">{{ card.value }}</dd>
            <dd v-if="card.unit || card.note" class="mt-1 text-[10px] text-sm-muted">{{ card.unit || card.note }}</dd>
          </div>
        </dl>
        <p v-else class="text-sm text-sm-muted" role="status">{{ error ? 'Report unavailable.' : 'Loading performance…' }}</p>
        <p v-if="stats?.booked_open" class="mt-3 text-xs text-sm-muted">Net P&amp;L includes {{ signed(stats.booked_open) }} USDT booked from positions that are still partly open.</p>
        <p v-if="stats?.pending_pnl" class="mt-3 text-xs text-amber-300">P&amp;L pending for {{ stats.pending_pnl }} closed trade(s). Totals include known results.</p>
      </div>
      <div class="border-t border-sm-line" :class="loading && report ? 'opacity-50' : ''">
        <TradeTable v-if="report?.trades.length" :trades="report.trades" />
        <div v-else class="px-5 py-10 text-center" role="status">
          <p class="text-sm font-semibold">{{ loading ? 'Loading trades…' : error ? 'Could not load this period' : 'No closed trades in this period' }}</p>
          <p v-if="!loading && !error" class="mt-2 text-xs text-sm-muted">Choose another period to see earlier results.</p>
        </div>
      </div>
      <footer class="px-5 py-4 border-t border-sm-line flex flex-wrap gap-3 items-center justify-between">
        <p class="text-[11px] text-sm-muted">P&amp;L uses the closing date. Open positions stay visible across all periods.</p>
        <div v-if="page || report?.has_more" class="flex items-center gap-4 text-xs">
          <button :disabled="page === 0 || loading" class="text-sm-teal font-bold disabled:opacity-40 cursor-pointer" @click="page--">Previous</button>
          <span class="text-sm-muted">Page {{ page + 1 }} of {{ Math.max(1, Math.ceil((stats?.closed || 0) / 25)) }}</span>
          <button :disabled="!report?.has_more || loading" class="text-sm-teal font-bold disabled:opacity-40 cursor-pointer" @click="page++">Next</button>
        </div>
      </footer>
    </section>
  </div>
</template>
