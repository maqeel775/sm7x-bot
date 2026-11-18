<script setup>
defineProps({ trades: { type: Array, required: true } })
const price = (v) => v == null ? '—' : Number(v).toLocaleString('en-US', { maximumFractionDigits: 8 })
const when = (v) => v ? new Date(v).toLocaleString('en-GB', { timeZone: 'UTC', year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—'
const signed = (v) => v == null ? 'Pending' : `${v > 0 ? '+' : ''}${Number(v).toFixed(2)}`
const reasons = { take_profit: 'Take profit', stop_loss: 'Stop loss', trailing_stop: 'Trailing stop', time_limit: 'Time limit', stopped: 'Bot stopped', closed_on_bybit: 'Closed on Bybit' }
</script>

<template>
  <div class="overflow-x-auto">
    <table class="w-full text-sm tabular-nums">
      <thead><tr class="border-b border-sm-line text-left text-xs text-sm-muted">
        <th class="px-5 py-3 whitespace-nowrap">Opened · UTC</th>
        <th class="px-3 py-3 whitespace-nowrap">Closed · UTC</th>
        <th class="px-3 py-3">Pair</th><th class="px-3 py-3 text-right">Size</th>
        <th class="px-3 py-3 text-right">Entry</th><th class="px-3 py-3 text-right">Exit</th>
        <th class="px-3 py-3">Result</th><th class="px-5 py-3 text-right whitespace-nowrap">Net P&amp;L · USDT</th>
      </tr></thead>
      <tbody class="divide-y divide-sm-line">
        <tr v-for="trade in trades" :key="trade.id">
          <td class="px-5 py-3 whitespace-nowrap text-sm-muted">{{ when(trade.opened_at) }}</td>
          <td class="px-3 py-3 whitespace-nowrap text-sm-muted">{{ when(trade.closed_at) }}</td>
          <td class="px-3 py-3 font-semibold whitespace-nowrap">{{ trade.symbol }}
            <span class="ml-1 text-xs" :class="trade.side === 'Buy' ? 'text-sm-teal' : 'text-red-300'">{{ trade.side === 'Buy' ? 'Long' : 'Short' }} {{ trade.leverage }}x</span>
          </td>
          <td class="px-3 py-3 text-right">{{ trade.qty }}</td>
          <td class="px-3 py-3 text-right">{{ price(trade.entry_price) }}</td>
          <td class="px-3 py-3 text-right">{{ price(trade.exit_price) }}</td>
          <td class="px-3 py-3 whitespace-nowrap">{{ trade.status === 'closed' ? reasons[trade.exit_reason] || 'Closed' : trade.status === 'closing' ? 'Closing' : 'Open' }}</td>
          <td class="px-5 py-3 text-right font-semibold" :class="trade.pnl > 0 ? 'text-sm-teal' : trade.pnl < 0 ? 'text-red-300' : ''">{{ trade.status === 'closed' ? signed(trade.pnl) : '—' }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
