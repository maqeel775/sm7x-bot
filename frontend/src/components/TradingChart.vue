<script setup>
import { onMounted, ref } from 'vue'

// Live market chart from TradingView (loaded from their site), with the SM7X
// logo shown behind the candles. The TradingView logo inside the chart belongs
// to their widget and cannot be changed. Fills whatever box it is placed in.
const props = defineProps({
  // Default is TradingView's combined Bitcoin price, which names no exchange.
  symbol: { type: String, default: 'CRYPTO:BTCUSD' },
  interval: { type: String, default: '15' },
})

const containerId = 'tradingview_widget'
const failed = ref(false)

function loadScript() {
  return new Promise((resolve, reject) => {
    if (window.TradingView) return resolve()
    const script = document.createElement('script')
    script.src = 'https://s3.tradingview.com/tv.js'
    script.async = true
    script.onload = resolve
    script.onerror = reject
    document.head.appendChild(script)
  })
}

onMounted(async () => {
  try {
    await loadScript()
    new window.TradingView.widget({
      autosize: true,
      symbol: props.symbol,
      interval: props.interval,
      timezone: 'Etc/UTC',
      theme: 'dark',
      style: '1',
      locale: 'en',
      toolbar_bg: '#0c0f0e',
      enable_publishing: false,
      hide_side_toolbar: true,
      allow_symbol_change: false,
      container_id: containerId,
    })
  } catch {
    failed.value = true
  }
})
</script>

<template>
  <div class="relative w-full h-full">
    <div :id="containerId" class="w-full h-full"></div>

    <!-- SM7X logo behind the candles. The "lighten" blend lets the brighter
         candles show through, so the logo reads as sitting behind them.
         Clicks pass through to the chart underneath. -->
    <div
      class="pointer-events-none absolute inset-0 grid place-items-center mix-blend-lighten select-none"
      aria-hidden="true"
    >
      <div class="flex items-center gap-3.5">
        <div class="grid grid-cols-3 gap-1 w-[52px] h-[52px]">
          <span
            v-for="n in 9"
            :key="n"
            class="rounded-[2px]"
            :class="n % 2 === 1 ? 'bg-[#0f5f48]' : 'bg-[#3a423e]'"
          ></span>
        </div>
        <span class="text-[64px] font-serif font-black tracking-widest leading-none text-[#3a423e]">
          SM<span class="text-[#0f5f48]">7X</span>
        </span>
      </div>
    </div>

    <p
      v-if="failed"
      class="absolute inset-x-0 bottom-6 px-6 text-center text-xs text-sm-muted"
    >
      The chart could not load. Check your internet connection.
    </p>
  </div>
</template>
