<script setup>
import { computed, onMounted, ref } from 'vue'
import { useTradingStore } from '@/stores/trading'

const trading = useTradingStore()
const trades = ref([])
const loading = ref(true)
const error = ref('')

onMounted(async () => {
  try {
    trades.value = await trading.loadTrades()
  } catch (err) {
    error.value = err.data?.detail ? err.message : 'Cannot reach the server. Is the backend running?'
  } finally {
    loading.value = false
  }
})

const closed = computed(() => trades.value.filter((t) => t.status === 'closed' && t.pnl !== null))
const totalPnl = computed(() => closed.value.reduce((sum, t) => sum + t.pnl, 0))
const winRate = computed(() =>
  closed.value.length ? Math.round((closed.value.filter((t) => t.pnl > 0).length / closed.value.length) * 100) : null,
)

const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' })
const signed = (v) => (v === null || v === undefined ? '—' : (v > 0 ? '+' : '') + usd.format(v))
const tone = (v) => (v > 0 ? 'text-sm-teal' : v < 0 ? 'text-red-300' : '')
const price = (v) => (v === null || v === undefined ? '—' : Number(v).toLocaleString(undefined, { maximumFractionDigits: 8 }))
const when = (v) => new Date(v).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
const reasons = {
  take_profit: 'Take profit',
  stop_loss: 'Stop loss',
  time_limit: 'Time limit',
  trailing_stop: 'Trailing stop',
  stopped: 'Bot stopped',
  closed_on_bybit: 'Closed on Bybit',
}
function result(t) {
  if (t.status === 'open') return 'Open'
  if (t.status === 'closing') return 'Closing'
  return reasons[t.exit_reason] || 'Closed'
}
function held(t) {
  if (!t.closed_at) return ''
  const minutes = Math.round((new Date(t.closed_at) - new Date(t.opened_at)) / 60000)
  return minutes >= 60 ? `${Math.floor(minutes / 60)}h ${minutes % 60}m` : `${minutes}m`
}
</script>

<template>
  <div class="space-y-5">
    <section v-if="closed.length" class="panel" aria-label="Totals">
      <dl class="grid grid-cols-3">
        <div class="px-6 py-5 border-r border-sm-line">
          <dt class="text-xs font-semibold text-sm-muted">Closed trades</dt>
          <dd class="mt-2 text-2xl font-extrabold tabular-nums">{{ closed.length }}</dd>
        </div>
        <div class="px-6 py-5 border-r border-sm-line">
          <dt class="text-xs font-semibold text-sm-muted">Total profit</dt>
          <dd class="mt-2 text-2xl font-extrabold tabular-nums" :class="tone(totalPnl)">{{ signed(totalPnl) }}</dd>
        </div>
        <div class="px-6 py-5">
          <dt class="text-xs font-semibold text-sm-muted">Winning trades</dt>
          <dd class="mt-2 text-2xl font-extrabold tabular-nums">{{ winRate }}%</dd>
        </div>
      </dl>
    </section>

    <section class="panel overflow-hidden">
      <div v-if="trades.length" class="overflow-x-auto">
        <table class="w-full text-sm tabular-nums">
          <thead>
            <tr class="border-b border-sm-line text-left text-xs text-sm-muted">
              <th scope="col" class="px-6 py-3 font-semibold whitespace-nowrap">Opened</th>
              <th scope="col" class="px-3 py-3 font-semibold">Pair</th>
              <th scope="col" class="px-3 py-3 font-semibold text-right">Size</th>
              <th scope="col" class="px-3 py-3 font-semibold text-right">Entry</th>
              <th scope="col" class="px-3 py-3 font-semibold text-right">Exit</th>
              <th scope="col" class="px-3 py-3 font-semibold">Result</th>
              <th scope="col" class="px-6 py-3 font-semibold text-right">Profit</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-sm-line">
            <tr v-for="t in trades" :key="t.id">
              <td class="px-6 py-3 whitespace-nowrap text-sm-muted">{{ when(t.opened_at) }}</td>
              <td class="px-3 py-3 font-semibold whitespace-nowrap">
                {{ t.symbol }}
                <span class="ml-1 text-xs font-bold" :class="t.side === 'Buy' ? 'text-sm-teal' : 'text-red-300'">
                  {{ t.side === 'Buy' ? 'Long' : 'Short' }} {{ t.leverage }}x
                </span>
              </td>
              <td class="px-3 py-3 text-right">{{ t.qty }}</td>
              <td class="px-3 py-3 text-right">{{ price(t.entry_price) }}</td>
              <td class="px-3 py-3 text-right">{{ price(t.exit_price) }}</td>
              <td class="px-3 py-3 whitespace-nowrap">
                {{ result(t) }}<span v-if="held(t)" class="text-xs text-sm-muted"> · {{ held(t) }}</span>
              </td>
              <td class="px-6 py-3 text-right font-semibold" :class="tone(t.pnl)">{{ signed(t.pnl) }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <p v-else-if="loading" class="px-6 py-14 text-center text-sm text-sm-muted">Loading trades</p>
      <p v-else-if="error" role="alert" class="px-6 py-14 text-center text-sm text-red-200">{{ error }}</p>
      <div v-else class="px-6 py-14 text-center">
        <p class="text-sm font-semibold">No trades yet</p>
        <p class="mt-1 text-xs text-sm-muted">Every trade your bot opens and closes will be listed here.</p>
      </div>
    </section>
  </div>
</template>
