<script setup>
import { useVisiblePolling } from '@/services/useVisiblePolling'
import ChartWatermark from './ChartWatermark.vue'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { CandlestickSeries, ColorType, createChart, LineStyle } from 'lightweight-charts'
import { api } from '@/services/api'
import TradingChart from '@/components/TradingChart.vue'

const props = defineProps({ fallback: { type: Object, required: true }, positions: { type: Array, required: true } })
const interval = ref('15')
const result = ref(null)
const error = ref(false)
const host = ref(null)
const trade = computed(() => result.value?.trade)
const symbol = computed(() => trade.value?.symbol || result.value?.symbol)
const live = computed(() => trade.value && trade.value.status !== 'closed'
  ? props.positions.find(p => p.symbol === trade.value.symbol && p.side === trade.value.side)
  : null)
const levels = computed(() => {
  const t = trade.value
  if (!t || t.status === 'closed') return []
  const data = result.value
  return [
    ['Entry', live.value?.entry_price || t.entry_price, '#73b6f4'], ['Mark', live.value?.mark_price, '#f6c253'], ['Take profit', t.take_profit, '#28d8a3'],
    ['Stop loss', t.stop_loss, '#ff858d'], ['Trailing trigger', data.trigger, '#ffbf64'],
    ['Trail activation', t.trailing?.immediate ? null : t.trailing?.active_price, '#c6a5ff'], ['Exit', t.exit_price, '#e6e9ed'],
  ].filter(([, price]) => price > 0)
})
// Before the price reaches the activation level there is no trailing stop yet, so nothing is missing.
const trailNote = computed(() => {
  const t = trade.value
  if (!t?.trailing || t.status === 'closed' || result.value?.trigger) return ''
  const start = t.trailing.immediate ? null : t.trailing.active_price
  return start > 0
    ? `Trailing stop starts when the price reaches ${number.format(start)}.`
    : 'The exchange has not reported the trailing stop level yet.'
})
const pnl = computed(() => trade.value?.status === 'closed' ? trade.value.pnl : live.value?.unrealised_pnl)
const money = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero' })
const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 10 })
const frames = [['1','1m'], ['5','5m'], ['15','15m'], ['60','1h'], ['240','4h']]
let generation = 0, chart, series, identity
let lines = [], prices = []

async function refresh() {
  const current = ++generation
  const cached = result.value
  const params = new URLSearchParams({ interval: interval.value })
  if (cached?.snapshot && cached.interval === interval.value) params.set('known_snapshot', cached.snapshot)
  try {
    const response = await api.get('/bot/position-chart?' + params)
    if (current !== generation) return
    result.value = { ...response, interval: interval.value, candles: response.candles ?? cached?.candles }
    error.value = false
  } catch {
    if (current === generation) error.value = true
  }
}

function destroy() {
  chart?.remove()
  chart = series = identity = null
  lines = []
}

function render() {
  if (!host.value || !symbol.value) { destroy(); return }
  const t = trade.value
  const data = result.value
  prices = levels.value.map(([, price]) => price)
  if (!chart) {
    chart = createChart(host.value, { autoSize: true,
      layout: { background: { type: ColorType.Solid, color: '#0c0f0e' }, textColor: '#a3b3ab', fontSize: 12, fontFamily: 'ui-monospace, Menlo, Consolas, monospace' },
      grid: {
        vertLines: { color: '#1d2822', style: LineStyle.Dotted },
        horzLines: { color: '#202b25', style: LineStyle.Solid },
      },
      rightPriceScale: {
        alignLabels: true, borderColor: '#36443d', ticksVisible: true, minimumWidth: 68,
        scaleMargins: { top: 0.1, bottom: 0.1 },
      },
      timeScale: {
        timeVisible: true, secondsVisible: false, borderColor: '#36443d',
        ticksVisible: true, minimumHeight: 32, tickMarkMaxCharacterLength: 8,
      },
      crosshair: {
        vertLine: { color: '#7d9286', style: LineStyle.Dashed, labelBackgroundColor: '#36483e' },
        horzLine: { color: '#7d9286', style: LineStyle.Dashed, labelBackgroundColor: '#36483e' },
      },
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
  lines = levels.value.map(([title, price, color]) => series.createPriceLine({
    price, color, lineWidth: 1, lineStyle: title === 'Entry' ? LineStyle.Solid : LineStyle.Dashed, axisLabelVisible: false,
  }))
  const key = (t?.id || data.exchange_name + '/' + symbol.value) + '/' + data.interval
  if (identity !== key && data.candles.length) {
    chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, data.candles.length - 55), to: data.candles.length + 3 })
    identity = key
  }
}
watch([result, host, live], render, { flush: 'post' })
const visible = useVisiblePolling(refresh, 10000, interval)
onBeforeUnmount(() => { generation++; destroy() })
</script>

<template>
  <section class="panel lg:col-span-2 overflow-hidden min-w-0 flex flex-col">
    <header class="chart-head">
      <div>
        <h2 class="font-bold text-lg">{{ symbol || props.fallback.title }}</h2>
        <p v-if="trade" class="text-xs text-sm-muted mt-1">{{ trade.exchange_name }} perpetual · UTC · {{ trade.status === 'closed' ? 'Last closed position' : 'Open position' }}</p>
      </div>
      <div v-if="pnl != null" class="text-right">
        <div class="text-xs text-sm-muted">{{ trade.status === 'closed' ? 'Closed P&L' : 'Open P&L' }}</div>
        <strong class="tabular-nums" :class="pnl < 0 ? 'text-red-300' : pnl > 0 ? 'text-sm-teal' : ''">{{ money.format(pnl) }} <small>USDT</small></strong>
      </div>
      <span v-if="!trade" class="text-xs text-sm-muted">{{ result?.exchange_name ? result.exchange_name + ' perpetual · UTC' : props.fallback.caption }}</span>
    </header>
    <div v-if="symbol" class="chart-tools">
      <div v-if="trade" class="flex items-center flex-wrap gap-2 text-xs">
        <strong :class="trade.side === 'Buy' ? 'text-sm-teal' : 'text-red-300'">{{ trade.side === 'Buy' ? 'Long' : 'Short' }} {{ trade.leverage }}×</strong>
        <span class="text-sm-muted">Qty {{ number.format(trade.qty) }}</span>
      </div>
      <div class="frames" role="group" aria-label="Candle interval">
        <button v-for="[value,label] in frames" :key="value" type="button" :aria-pressed="interval === value" @click="interval = value">{{ label }}</button>
      </div>
    </div>
    <p v-if="error" class="text-xs text-amber-300 px-6 py-2">Chart update unavailable · retrying</p>
    <div class="chart-plot relative isolate">
      <div v-if="symbol" ref="host" class="h-full w-full" :aria-label="symbol + ' perpetual chart'"></div>
      <ChartWatermark v-if="symbol" />
      <TradingChart v-else-if="result && visible && props.fallback.symbol" :symbol="props.fallback.symbol" :key="props.fallback.symbol" />
      <p v-else-if="!error" class="px-6 py-4 text-sm text-sm-muted">Loading chart…</p>
    </div>
    <dl v-if="levels.length" class="levels" aria-label="Position price levels">
      <div v-for="[label, price, color] in levels" :key="label">
        <dt><i :style="{ backgroundColor: color }"></i>{{ label }}</dt>
        <dd>{{ number.format(price) }}</dd>
      </div>
    </dl>
    <p v-if="trailNote" class="text-xs text-sm-muted px-6 py-2">{{ trailNote }}</p>
  </section>
</template>

<style scoped>
.chart-head, .chart-tools { display:flex; align-items:center; justify-content:space-between; gap:.75rem; padding:1rem 1.25rem; border-bottom:1px solid #24312b }
.chart-tools { flex-wrap:wrap; padding-block:.55rem }
.chart-head small { font-size:.68rem; font-weight:500 }
.frames { display:inline-flex; gap:2px; padding:3px; border:1px solid #29352f; border-radius:8px }
.frames button { min-width:2rem; padding:.35rem; font-size:.75rem; font-weight:600; color:#a1aea8; border-radius:5px; cursor:pointer }
.frames button:hover { background:#1e2924 }
.frames button[aria-pressed=true] { background:#18382c; color:#86efc6 }
.frames button:focus-visible { outline:2px solid #86efc6 }
/* Grow with the panel when the Exchanges panel beside it is taller, so no empty band is left below. */
.chart-plot { flex:1 1 auto; min-height:clamp(290px,32vw,408px) }
.levels { display:grid; grid-template-columns:repeat(auto-fit,minmax(96px,1fr)); gap:1rem .6rem; padding:1rem 1.25rem; border-top:1px solid #24312b }
.levels dt { display:flex; align-items:center; gap:.4rem; font-size:.7rem; color:#abb8b2 }
.levels i { width:9px; height:2px; flex:none }
.levels dd { margin:.25rem 0 0; font-size:.84rem; font-weight:600; font-variant-numeric:tabular-nums }
</style>
