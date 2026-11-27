import { computed } from 'vue'
import { useTradingStore } from '@/stores/trading'
import { useVisiblePolling } from '@/services/useVisiblePolling'

// Live unrealised P&L per open bot trade, from the exchange summary (the same figures as Overview).
// Returns a function: trade -> unrealised P&L in USDT, or null when the exchange has not reported it.
export function useLiveUnrealised(intervalMs = 15000) {
  const trading = useTradingStore()
  const connected = computed(() => trading.exchanges[0] || null)
  const positions = computed(() => (connected.value ? trading.summaries[connected.value.id]?.positions : null))
  async function refresh() {
    if (!connected.value) return
    try {
      await trading.loadSummary(connected.value.id)
    } catch {
      // keep showing the last known figures
    }
  }
  useVisiblePolling(refresh, intervalMs, () => connected.value?.id)
  return (trade) => {
    const position = positions.value?.find((p) => p.symbol === trade.symbol && p.side === trade.side)
    return position ? position.unrealised_pnl : null
  }
}
