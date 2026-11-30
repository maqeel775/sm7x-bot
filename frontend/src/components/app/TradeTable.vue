<script setup>
defineProps({ trades: { type: Array, required: true }, openPositions: { type: Boolean, default: false }, unrealised: { type: Function, default: null } })
const price = (v) => v == null ? '—' : Number(v).toLocaleString('en-US', { maximumFractionDigits: 8 })
const date = (v) => v ? new Date(v).toLocaleDateString('en-GB', { timeZone: 'UTC', year: 'numeric', month: 'short', day: 'numeric' }) : '—'
const time = (v) => v ? new Date(v).toLocaleTimeString('en-GB', { timeZone: 'UTC', hour: '2-digit', minute: '2-digit' }) : ''
const pnlTone = (v) => v == null ? 'text-sm-muted' : v > 0 ? 'text-sm-teal' : v < 0 ? 'text-red-300' : 'text-white'
const signed = (v) => `${v > 0 ? '+' : ''}${Number(v).toFixed(2)}`
const settlementLabels = { fills: 'Matching exchange fills', fees: 'Verifying fees', funding: 'Verifying funding', exchange: 'Retrying exchange', connection: 'Checking connection' }
const reasons = { take_profit: 'Take profit', stop_loss: 'Stop loss', trailing_stop: 'Trailing stop', time_limit: 'Time limit', stopped: 'Bot stopped', closed_on_exchange: 'Closed on exchange', closed_on_bybit: 'Closed on Bybit', trend_flip: 'Trend reversed', breakeven_stop: 'Breakeven stop', half_profit: 'Half profit booked', rest_profit: 'Rest booked in profit' }
// A half or rest exit is only called profit when its result is one.
const lossReasons = { half_profit: 'Half closed at a loss', rest_profit: 'Rest closed at a loss' }
const reason = (t) => (t.pnl < 0 && lossReasons[t.exit_reason]) || reasons[t.exit_reason] || 'Closed'
</script>

<template>
  <div class="overflow-x-auto" tabindex="0" role="region" :aria-label="openPositions ? 'Open positions table' : 'Closed trades table'">
    <table class="w-full text-sm tabular-nums" :class="openPositions ? 'min-w-[740px]' : 'min-w-[880px]'">
      <thead class="bg-white/[0.025] text-[11px] uppercase tracking-wider text-sm-muted">
        <tr class="text-left border-b border-sm-line">
          <th scope="col" class="px-5 py-3 font-semibold">Position</th>
          <th scope="col" class="px-4 py-3 font-semibold whitespace-nowrap">Opened · UTC</th>
          <th v-if="!openPositions" scope="col" class="px-4 py-3 font-semibold whitespace-nowrap">Closed · UTC</th>
          <th scope="col" class="px-4 py-3 font-semibold text-right">Entry</th>
          <th scope="col" class="px-4 py-3 font-semibold text-right whitespace-nowrap">{{ openPositions ? 'Take profit' : 'Exit' }}</th>
          <template v-if="openPositions">
            <th scope="col" class="px-4 py-3 font-semibold text-right whitespace-nowrap">Stop loss</th>
            <th scope="col" class="px-5 py-3 font-semibold text-right whitespace-nowrap">Unr. PnL · USDT</th>
          </template>
          <template v-else>
            <th scope="col" class="px-4 py-3 font-semibold">Result</th>
            <th scope="col" class="px-5 py-3 font-semibold text-right whitespace-nowrap">Net P&amp;L · USDT</th>
          </template>
        </tr>
      </thead>
      <tbody class="divide-y divide-sm-line">
        <tr v-for="trade in trades" :key="trade.id" class="hover:bg-white/[0.025] transition-colors">
          <th scope="row" class="px-5 py-4 text-left font-normal whitespace-nowrap">
            <div class="flex items-center gap-2">
              <span class="font-bold">{{ trade.symbol }}</span>
              <span class="px-1.5 py-0.5 rounded text-[10px] font-bold" :class="trade.side === 'Buy' ? 'bg-sm-teal/10 text-sm-teal' : 'bg-red-400/10 text-red-300'">{{ trade.side === 'Buy' ? 'Long' : 'Short' }} · {{ trade.leverage }}×</span>
              <span v-if="trade.strategy === 'trend'" class="px-1.5 py-0.5 rounded text-[10px] font-bold bg-violet-400/10 text-violet-300">Trend 4h</span><span v-if="trade.strategy === 'donchian'" class="px-1.5 py-0.5 rounded text-[10px] font-bold bg-sky-400/10 text-sky-300">Breakout 4h</span>
            </div>
            <p class="mt-1.5 text-[11px] text-sm-muted">Qty {{ price(trade.qty) }}<span v-if="trade.status === 'closing'" class="ml-2 text-amber-300">Closing</span><span v-if="!openPositions && trade.part === 'half'" class="ml-2 text-sm-teal">First half</span><span v-if="!openPositions && trade.part === 'rest'" class="ml-2">Second half</span></p>
            <p v-if="openPositions && trade.booked_pnl != null" class="mt-1 text-[11px] font-semibold" :class="trade.booked_pnl >= 0 ? 'text-sm-teal' : 'text-red-300'">Half booked {{ signed(trade.booked_pnl) }} USDT</p>
          </th>
          <td class="px-4 py-4 whitespace-nowrap"><p class="text-xs">{{ date(trade.opened_at) }}</p><p class="mt-1 text-[11px] text-sm-muted">{{ time(trade.opened_at) }}</p></td>
          <td v-if="!openPositions" class="px-4 py-4 whitespace-nowrap"><p class="text-xs">{{ date(trade.closed_at) }}</p><p class="mt-1 text-[11px] text-sm-muted">{{ time(trade.closed_at) }}</p></td>
          <td class="px-4 py-4 text-right whitespace-nowrap">{{ price(trade.entry_price) }}</td>
          <td class="px-4 py-4 text-right whitespace-nowrap" :class="openPositions ? 'text-sm-teal' : ''">{{ openPositions ? (trade.strategy === 'trend' || trade.strategy === 'donchian' ? 'Trend exit' : trade.floating_tp ? 'Trailing exit' : price(trade.take_profit)) : price(trade.exit_price) }}</td>
          <template v-if="openPositions">
            <td class="px-4 py-4 text-right whitespace-nowrap text-red-300">{{ price(trade.stop_loss) }}</td>
            <td class="px-5 py-4 text-right font-bold whitespace-nowrap" :class="pnlTone(unrealised?.(trade))">{{ unrealised?.(trade) == null ? '—' : signed(unrealised(trade)) }}</td>
          </template>
          <template v-else>
            <td class="px-4 py-4 whitespace-nowrap"><span class="rounded-md border border-sm-line bg-white/[0.025] px-2 py-1 text-[11px] text-gray-300">{{ reason(trade) }}</span></td>
            <td class="px-5 py-4 text-right font-bold whitespace-nowrap" :class="trade.pnl > 0 ? 'text-sm-teal' : trade.pnl < 0 ? 'text-red-300' : 'text-sm-muted'"><template v-if="trade.pnl != null">{{ signed(trade.pnl) }}</template>
              <template v-else>
                <span class="text-xs font-medium">{{ settlementLabels[trade.settlement_wait] || 'Matching exchange fills' }}</span>
                <p v-if="trade.pnl_before_funding != null" class="text-[11px] font-normal">{{ signed(trade.pnl_before_funding) }} before funding</p>
              </template>
            </td>
          </template>
        </tr>
      </tbody>
    </table>
  </div>
</template>
