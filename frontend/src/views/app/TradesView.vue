<script setup>
// Filled from the backend once the bot records trades.
const columns = ['Time', 'Pair', 'Side', 'Size', 'Entry', 'Exit', 'Profit']
const trades = []
</script>

<template>
  <section class="panel overflow-hidden">
    <div class="overflow-x-auto">
      <table class="w-full text-sm">
        <thead>
          <tr class="border-b border-sm-line text-left">
            <th
              v-for="column in columns"
              :key="column"
              scope="col"
              class="px-6 py-3 text-xs font-semibold text-sm-muted whitespace-nowrap last:text-right"
            >
              {{ column }}
            </th>
          </tr>
        </thead>
        <tbody v-if="trades.length">
          <tr v-for="trade in trades" :key="trade.id" class="border-b border-sm-line last:border-b-0">
            <td v-for="column in columns" :key="column" class="px-6 py-3 tabular-nums last:text-right">
              {{ trade[column.toLowerCase()] }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="!trades.length" class="px-6 py-14 text-center">
      <p class="text-sm font-semibold">No trades yet</p>
      <p class="mt-1 text-xs text-sm-muted">Every trade your bot opens and closes will be listed here.</p>
    </div>
  </section>
</template>
