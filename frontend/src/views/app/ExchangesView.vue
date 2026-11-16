<script setup>
import { reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { useTradingStore } from '@/stores/trading'
import NavIcon from '@/components/app/NavIcon.vue'

const route = useRoute()
const trading = useTradingStore()

const preselected = trading.supported.includes(route.query.exchange) ? route.query.exchange : trading.supported[0]

const form = reactive({ exchangeName: preselected, apiKey: '', apiSecret: '', withdrawalsOff: false })
const showSecret = ref(false)
const busy = ref(false)
const message = reactive({ text: '', ok: false })

async function submit() {
  message.text = ''
  if (!form.apiKey.trim() || !form.apiSecret.trim()) {
    message.text = 'Paste both the API key and the API secret.'
    message.ok = false
    return
  }
  if (!form.withdrawalsOff) {
    message.text = 'Confirm that withdrawals are turned off on this key.'
    message.ok = false
    return
  }

  busy.value = true
  try {
    await trading.connect({
      exchangeName: form.exchangeName,
      apiKey: form.apiKey.trim(),
      apiSecret: form.apiSecret.trim(),
    })
    message.text = `${form.exchangeName} connected.`
    message.ok = true
    form.apiKey = ''
    form.apiSecret = ''
    form.withdrawalsOff = false
  } catch (error) {
    if (error.status === 404 || error.status === 405) {
      message.text = 'Exchange connection is not built yet. It is the next build step.'
    } else if (error.status === undefined || error.status >= 502) {
      message.text = 'Cannot reach the server. Is the backend running?'
    } else {
      message.text = error.message
    }
    message.ok = false
  } finally {
    busy.value = false
  }
}

const checklist = [
  { title: 'Turn on trading', text: 'Enable Read-Write with Futures/Spot trading on the key.' },
  { title: 'Leave withdrawals off', text: 'Never enable Withdrawals or Transfers for a bot key.' },
  { title: 'Copy the secret once', text: 'Most exchanges show the secret a single time, when the key is created.' },
]
</script>

<template>
  <div class="grid lg:grid-cols-3 gap-5 items-start">
    <!-- Connect form -->
    <section class="panel lg:col-span-2">
      <header class="px-6 py-4 border-b border-sm-line">
        <h2 class="text-sm font-bold">Connect an exchange</h2>
      </header>

      <form class="p-6 space-y-6" novalidate @submit.prevent="submit">
        <fieldset>
          <legend class="text-xs font-semibold text-sm-muted mb-2">Exchange</legend>
          <div class="grid grid-cols-3 gap-3">
            <label v-for="name in trading.supported" :key="name" class="cursor-pointer">
              <input v-model="form.exchangeName" type="radio" name="exchange" :value="name" class="peer sr-only" />
              <span
                class="flex items-center justify-center h-12 rounded-lg border border-[#27312c] text-sm font-bold text-sm-muted transition-colors peer-checked:border-sm-teal peer-checked:text-white peer-checked:bg-sm-teal/[0.08] peer-focus-visible:ring-2 peer-focus-visible:ring-sm-teal/40"
              >
                {{ name }}
              </span>
            </label>
          </div>
        </fieldset>

        <div>
          <label for="ex_key" class="block text-xs font-semibold text-sm-muted mb-2">API key</label>
          <input
            id="ex_key"
            v-model="form.apiKey"
            type="text"
            autocomplete="off"
            spellcheck="false"
            placeholder="Paste the public key"
            class="field font-mono"
          />
        </div>

        <div>
          <label for="ex_secret" class="block text-xs font-semibold text-sm-muted mb-2">API secret</label>
          <div class="relative">
            <input
              id="ex_secret"
              v-model="form.apiSecret"
              :type="showSecret ? 'text' : 'password'"
              autocomplete="off"
              spellcheck="false"
              placeholder="Paste the secret key"
              class="field font-mono pr-16"
            />
            <button
              type="button"
              class="absolute right-2 top-1/2 -translate-y-1/2 px-2 py-1 text-xs font-semibold text-sm-muted hover:text-sm-teal cursor-pointer"
              @click="showSecret = !showSecret"
            >
              {{ showSecret ? 'Hide' : 'Show' }}
            </button>
          </div>
        </div>

        <label class="flex items-start gap-3 text-sm text-gray-300 leading-snug cursor-pointer">
          <input v-model="form.withdrawalsOff" type="checkbox" class="mt-0.5 w-4 h-4 shrink-0 accent-sm-teal" />
          Withdrawals and transfers are turned off on this key.
        </label>

        <div
          v-if="message.text"
          :role="message.ok ? 'status' : 'alert'"
          class="p-3 rounded-lg text-xs font-semibold leading-relaxed border"
          :class="
            message.ok
              ? 'bg-sm-teal/10 text-sm-teal border-sm-teal/30'
              : 'bg-red-900/25 text-red-200 border-red-900/60'
          "
        >
          {{ message.text }}
        </div>

        <button
          type="submit"
          :disabled="busy"
          class="h-12 px-6 rounded-lg bg-sm-teal hover:bg-emerald-400 text-black text-sm font-extrabold transition-colors cursor-pointer disabled:opacity-60 disabled:cursor-progress"
        >
          {{ busy ? 'Connecting' : 'Connect exchange' }}
        </button>
      </form>
    </section>

    <!-- Key checklist -->
    <aside class="panel">
      <header class="px-6 py-4 border-b border-sm-line">
        <h2 class="text-sm font-bold">Before you paste a key</h2>
      </header>
      <ul class="p-6 space-y-5">
        <li v-for="item in checklist" :key="item.title" class="flex items-start gap-3">
          <NavIcon name="check" class="w-4 h-4 shrink-0 text-sm-teal mt-0.5" />
          <div>
            <p class="text-sm font-semibold">{{ item.title }}</p>
            <p class="mt-1 text-xs text-sm-muted leading-relaxed">{{ item.text }}</p>
          </div>
        </li>
      </ul>
      <p class="px-6 py-4 border-t border-sm-line text-xs text-sm-muted">
        Need the full steps?
        <RouterLink :to="{ name: 'help' }" class="font-bold text-sm-teal hover:underline">Open Help</RouterLink>
      </p>
    </aside>

    <!-- Connected exchanges -->
    <section class="panel lg:col-span-3">
      <header class="px-6 py-4 border-b border-sm-line">
        <h2 class="text-sm font-bold">Connected exchanges</h2>
      </header>
      <ul v-if="trading.hasExchange" class="divide-y divide-sm-line">
        <li v-for="item in trading.exchanges" :key="item.id" class="flex items-center justify-between px-6 py-4">
          <p class="text-sm font-semibold">{{ item.exchange_name }}</p>
          <p class="text-xs text-sm-teal font-semibold">Connected</p>
        </li>
      </ul>
      <div v-else class="px-6 py-10 text-center">
        <p class="text-sm font-semibold">No exchange connected</p>
        <p class="mt-1 text-xs text-sm-muted">Exchanges you connect will be listed here.</p>
      </div>
    </section>
  </div>
</template>
