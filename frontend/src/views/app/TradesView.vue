<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useTradingStore } from '@/stores/trading'
import TradeTable from '@/components/app/TradeTable.vue'

const trading = useTradingStore()
const report = ref(null)
const mode = ref('today')
const selectedDay = ref('')
const page = ref(0)
const loading = ref(false)
const error = ref('')
let requestId = 0
let active = true
let midnightTimer

async function refresh() {
  const id = ++requestId
  loading.value = true
  try {
    const next = await trading.loadDailyTrades(mode.value === 'history' ? selectedDay.value : '', page.value * 100)
    if (!active || id !== requestId) return
    if (mode.value === 'today' && report.value && next.today !== report.value.today && page.value) {
      page.value = 0
      return
    }
    report.value = next
    error.value = ''
  } catch (err) {
    if (active && id === requestId) error.value = err.data?.detail ? err.message : 'Could not load trades. Please retry.'
  } finally {
    if (active && id === requestId) loading.value = false
  }
}
watch([mode, selectedDay, page], refresh, { immediate: true })
const timer = setInterval(() => { if (!loading.value) refresh() }, 15000)
function scheduleMidnight() {
  const now = new Date()
  const next = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1)
  midnightTimer = setTimeout(() => { refresh(); scheduleMidnight() }, next - now.getTime() + 100)
}
scheduleMidnight()
onBeforeUnmount(() => { active = false; clearInterval(timer); clearTimeout(midnightTimer) })

const yesterday = computed(() => {
  const day = report.value?.today || new Date().toISOString().slice(0, 10)
  return new Date(new Date(`${day}T00:00:00Z`).getTime() - 86400000).toISOString().slice(0, 10)
})
function chooseMode(value) {
  page.value = 0
  if (value === 'history' && !selectedDay.value) selectedDay.value = report.value?.days[0]?.day || yesterday.value
  mode.value = value
}
function chooseDate(value) { selectedDay.value = value; page.value = 0 }
const stats = computed(() => report.value?.stats)
const signed = (v) => `${v > 0 ? '+' : ''}${Number(v || 0).toFixed(2)}`
const cards = computed(() => !stats.value ? [] : [
  ['Entries', stats.value.trades], ['Closed trades', stats.value.closed],
  ['Winning P&L · USDT', signed(stats.value.profit)], ['Losing P&L · USDT', signed(stats.value.loss)],
  ['Net P&L · USDT', signed(stats.value.pnl)], ['Win rate', stats.value.win_rate == null ? '—' : `${stats.value.win_rate}%`],
])
</script>

<template>
  <div class="space-y-5">
    <p class="text-sm text-sm-muted">Daily stats reset at 00:00 UTC. Closed trades stay in History. Positions held across midnight remain open; their realized P&amp;L counts on the day they close.</p>
    <p v-if="error" role="alert" class="text-sm text-red-200">{{ error }}</p>
    <section class="panel overflow-hidden">
      <header class="px-5 py-4 border-b border-sm-line"><h2 class="font-bold">Open positions · all dates</h2></header>
      <TradeTable v-if="report?.open_trades.length" :trades="report.open_trades" />
      <p v-else class="px-5 py-6 text-sm text-sm-muted">{{ loading && !report ? 'Loading positions…' : 'No open bot positions.' }}</p>
    </section>
    <section class="panel overflow-hidden">
      <header class="flex flex-wrap items-center gap-3 px-5 py-4 border-b border-sm-line">
        <div class="flex gap-2" aria-label="Trade period">
          <button v-for="tab in [['today', 'Today · UTC'], ['history', 'History']]" :key="tab[0]" type="button" :aria-pressed="mode === tab[0]" class="px-4 py-2 rounded-lg text-sm font-bold border cursor-pointer" :class="mode === tab[0] ? 'border-sm-teal text-sm-teal' : 'border-sm-line text-sm-muted'" @click="chooseMode(tab[0])">{{ tab[1] }}</button>
        </div>
        <label v-if="mode === 'history'" class="text-xs text-sm-muted flex items-center gap-2">UTC date
          <input type="date" :value="selectedDay" :max="yesterday" class="bg-black border border-sm-line rounded-lg p-2 text-white" @change="chooseDate($event.target.value || yesterday)" />
        </label>
        <button type="button" :disabled="loading" class="ml-auto text-sm text-sm-teal disabled:opacity-50 cursor-pointer" @click="refresh">{{ loading ? 'Updating…' : 'Refresh' }}</button>
      </header>
      <div v-if="mode === 'history' && report?.days.length" class="flex gap-2 flex-wrap px-5 py-3 border-b border-sm-line" aria-label="Recent history dates">
        <button v-for="day in report.days.slice(0, 7)" :key="day.day" class="text-xs rounded-lg border px-3 py-2 cursor-pointer" :class="day.day === selectedDay ? 'border-sm-teal text-sm-teal' : 'border-sm-line text-sm-muted'" @click="chooseDate(day.day)">{{ day.day }} · {{ signed(day.pnl) }} USDT</button>
      </div>
      <p v-if="stats" class="px-5 pt-4 text-xs text-sm-muted">{{ stats.day }} · 00:00–24:00 UTC · Entries count by opening date; P&amp;L and closed trades count by closing date.</p>
      <dl class="grid grid-cols-2 lg:grid-cols-3">
        <div v-for="[label, value] in cards" :key="label" class="px-5 py-4">
          <dt class="text-xs text-sm-muted">{{ label }}</dt><dd class="mt-1 text-xl font-bold tabular-nums">{{ value }}</dd>
        </div>
      </dl>
      <p v-if="stats?.pending_pnl" class="px-5 pb-3 text-xs text-amber-300">P&amp;L is pending for {{ stats.pending_pnl }} closed trade(s); totals include known results.</p>
      <TradeTable v-if="report?.trades.length" :trades="report.trades" />
      <p v-else class="px-5 py-10 text-center text-sm text-sm-muted">{{ loading ? 'Loading trades…' : 'No closed trades for this UTC date.' }}</p>
      <footer v-if="page || report?.has_more" class="px-5 py-4 border-t border-sm-line flex justify-between items-center text-sm">
        <button :disabled="page === 0 || loading" class="text-sm-teal disabled:opacity-40 cursor-pointer" @click="page--">Previous</button>
        <span class="text-sm-muted">Page {{ page + 1 }}</span>
        <button :disabled="!report?.has_more || loading" class="text-sm-teal disabled:opacity-40 cursor-pointer" @click="page++">Next</button>
      </footer>
    </section>
  </div>
</template>
