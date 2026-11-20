<script setup>
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { CandlestickSeries, ColorType, createChart, LineStyle } from 'lightweight-charts'
import { api } from '@/services/api'
import TradingChart from '@/components/TradingChart.vue'

const props = defineProps({ fallback: { type: Object, required: true }, positions: { type: Array, required: true } })
const interval = ref('15')
const result = ref(null)
const error = ref(false)
const host = ref(null)
const trade = computed(() => result.value?.trade)
const live = computed(() => trade.value && trade.value.status !== 'closed'
  ? props.positions.find(p => p.symbol === trade.value.symbol && p.side === trade.value.side)
  : null)
let timer, generation = 0, chart, series, identity
let lines = [], prices = []

async function refresh() {
  const current = ++generation
  clearTimeout(timer)
  try {
    const response = await api.get('/bot/position-chart?interval=' + interval.value)
    if (current !== generation) return
    result.value = { ...response, interval: interval.value }
    error.value = false
  } catch {
    if (current === generation) error.value = true
  } finally {
    if (current === generation) timer = setTimeout(refresh, 10000)
  }
}

function destroy() {
  chart?.remove()
  chart = series = identity = null
  lines = []
}

function render() {
  if (!host.value || !trade.value) { destroy(); return }
  const t = trade.value
  const data = result.value
  const levels = [
    ['Entry', live.value?.entry_price || t.entry_price, '#73b6f4'], ['Mark', live.value?.mark_price, '#f6c253'], ['TP', t.take_profit, '#28d8a3'],
    ['SL', t.stop_loss, '#ff858d'], ['Trigger', data.trigger, '#ffbf64'],
    ['Trail activation', t.trailing?.active_price, '#c6a5ff'], ['Exit', t.exit_price, '#e6e9ed'],
  ].filter(([, price]) => price > 0)
  prices = levels.map(([, price]) => price)
  if (!chart) {
    chart = createChart(host.value, { autoSize: true,
      layout: { background: { type: ColorType.Solid, color: '#0c0f0e' }, textColor: '#a7b7b1' },
      grid: { vertLines: { color: '#1b2420' }, horzLines: { color: '#1b2420' } },
      rightPriceScale: { alignLabels: true }, timeScale: { timeVisible: true, secondsVisible: false },
    })
    series = chart.addSeries(CandlestickSeries, { upColor: '#20be93', downColor: '#e56375',
      borderVisible: false, wickUpColor: '#20be93', wickDownColor: '#e56375',
      autoscaleInfoProvider: original => {
        const info = original()
        if (info?.priceRange && prices.length) {
          info.priceRange.minValue = Math.min(info.priceRange.minValue, ...prices)
          info.priceRange.maxValue = Math.max(info.priceRange.maxValue, ...prices)
        }
        return info
      },
    })
  }
  const decimals = Math.min(10, Math.max(2, ...[...prices, ...data.candles.slice(-30).map(c => c.close)]
    .map(n => (Number(n).toFixed(10).replace(/0+$/, '').split('.')[1] || '').length)))
  series.applyOptions({ priceFormat: { type: 'price', precision: decimals, minMove: 10 ** -decimals } })
  series.setData(data.candles)
  lines.forEach(line => series.removePriceLine(line))
  lines = levels.map(([title, price, color]) => series.createPriceLine({
    title, price, color, lineWidth: 1, lineStyle: LineStyle.Dashed, axisLabelVisible: true,
  }))
  const key = t.id + '/' + data.interval
  if (identity !== key && data.candles.length) {
    chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, data.candles.length - 55), to: data.candles.length + 3 })
    identity = key
  }
}
watch([result, host, live], render, { flush: 'post' })
watch(interval, refresh)
onMounted(refresh)
onBeforeUnmount(() => { generation++; clearTimeout(timer); destroy() })
</script>

<template>
  <section class="panel lg:col-span-2 overflow-hidden min-w-0">
    <header class="flex flex-wrap items-center justify-between gap-3 px-6 py-4 border-b border-sm-line">
      <div>
        <h2 class="text-sm font-bold">{{ trade ? trade.symbol + ' perpetual' : props.fallback.title }}</h2>
        <p class="text-xs text-sm-muted mt-1" v-if="trade">
          {{ trade.status === 'closed' ? 'Last closed position' : 'Open position' }} ·
          {{ trade.side === 'Buy' ? 'Long' : 'Short' }} {{ trade.leverage }}× · Qty {{ trade.qty }} · Bybit · UTC
          <span v-if="live?.unrealised_pnl != null"> · Open P&amp;L {{ live.unrealised_pnl }} USDT</span>
        </p>
      </div>
      <select v-if="trade" v-model="interval" aria-label="Candle interval" class="bg-sm-panel text-xs border border-sm-line rounded px-2 py-1">
        <option v-for="n in ['1','5','15','60','240']" :key="n" :value="n">{{ Number(n) >= 60 ? Number(n)/60 + 'h' : n + 'm' }}</option>
      </select>
      <span v-else class="text-xs text-sm-muted">{{ props.fallback.caption }}</span>
    </header>
    <p v-if="error" class="text-xs text-amber-300 px-6 py-2">Chart update unavailable · retrying</p>
    <div class="h-[360px]">
      <div v-if="trade" ref="host" class="h-full w-full" :aria-label="trade.symbol + ' position chart'"></div>
      <TradingChart v-else-if="result" :symbol="props.fallback.symbol" :key="props.fallback.symbol" />
      <p v-else-if="!error" class="px-6 py-4 text-sm text-sm-muted">Loading chart…</p>
    </div>
    <p v-if="trade?.trailing && !result.trigger" class="text-xs text-sm-muted px-6 py-2">
      {{ trade.status === 'closed' ? 'Final trailing trigger unavailable.' : 'Exchange trigger unavailable.' }}
    </p>
  </section>
</template>
