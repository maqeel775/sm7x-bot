<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { useTradingStore } from '@/stores/trading'
import NavIcon from '@/components/app/NavIcon.vue'
import ApiKeyGuideModal from '@/components/app/ApiKeyGuideModal.vue'

const route = useRoute()
const trading = useTradingStore()
const auth = useAuthStore()

// One exchange at a time: while one is connected the form is replaced by its details.
const current = computed(() => trading.exchanges[0] || null)

// ---- Plan: step 2, chosen for the balance the bot reads from the connected exchange ----
const plan = computed(() => trading.subscription)
const account = computed(() => trading.account)
const belowMinimum = computed(() => account.value?.equity != null && account.value.equity < account.value.minimum)
const freeWeek = computed(() => trading.plans.find((item) => item.trial) || null)
// Paid plans, one row per balance tier: { tier, limit, week, 2weeks, month, eligible, recommended }
const tiers = computed(() => {
  const rows = new Map()
  for (const item of trading.plans.filter((p) => !p.trial)) {
    const row = rows.get(item.tier) || { tier: item.tier, limit: item.max_balance, eligible: item.eligible, recommended: item.recommended }
    row[item.period] = item
    rows.set(item.tier, row)
  }
  return [...rows.values()]
})

function usd(value) {
  return `$${Math.round(value).toLocaleString('en-US')}`
}

// Only the plan of the user's balance can be chosen (owner, 9 Dec 2026); the others say why.
function notYourTier(row) {
  return row.limit != null && account.value?.equity > row.limit ? 'Too small for your balance' : 'For bigger balances'
}

function tierLabel(limit) {
  // the smallest plan starts at the minimum balance, not at $0
  if (limit && limit === tiers.value[0]?.limit && account.value?.minimum) return `${usd(account.value.minimum)} – ${usd(limit)}`
  return limit ? `Up to ${usd(limit)}` : 'Above $100,000'
}
const planEnded = computed(() => Boolean(plan.value && !plan.value.active))
const subscribing = ref('')
// A paid plan the user picked in the table; activated with the button under it (no payment yet).
const selected = ref(null)
const canChoose = computed(() => account.value?.equity != null && !belowMinimum.value && !account.value?.error)
// Start with the month plan of the user's balance tier picked, so Activate plan is one tap away.
watch([tiers, canChoose], () => {
  if (selected.value || !canChoose.value) return
  const row = tiers.value.find((item) => item.recommended && item.eligible)
  selected.value = row?.month || null
}, { immediate: true })
const planMessage = reactive({ text: '', ok: false })

onMounted(() => {
  trading.loadSubscription().catch(() => {
    planMessage.text = 'Could not load your plan. Refresh the page to try again.'
  })
})

async function choosePlan(item) {
  if (!item.available || subscribing.value) return
  subscribing.value = item.id
  planMessage.text = ''
  try {
    const active = await trading.subscribe(item.id)
    planMessage.text = `${active.name} active until ${formatUtc(active.expires_at)}. Start the bot on the Bot page.`
    planMessage.ok = true
    selected.value = null
  } catch (error) {
    planMessage.text = error.data?.detail ? error.message : 'Cannot reach the server. Is the backend running?'
    planMessage.ok = false
  } finally {
    subscribing.value = ''
  }
}

// Plans end at 00:00 UTC, when the UTC date changes, so ends are shown in UTC
// (the bot's day) with the same moment in the viewer's own time beside it.
function formatUtc(value) {
  const text = new Date(value).toLocaleString('en-GB', {
    timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short', year: 'numeric',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  })
  return `${text} UTC`
}

function formatLocal(value) {
  return new Date(value).toLocaleString(undefined, {
    weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit',
  })
}

function daysLeft(value) {
  const ms = new Date(value) - Date.now()
  if (ms <= 0) return 'ended'
  const days = Math.floor(ms / 86_400_000)
  const hours = Math.floor((ms % 86_400_000) / 3_600_000)
  if (!days) return hours ? `${hours} h left` : 'less than an hour left'
  return `${days} day${days === 1 ? '' : 's'} ${hours} h left`
}

const preselected = trading.supported.includes(route.query.exchange) ? route.query.exchange : trading.supported[0]

const form = reactive({ exchangeName: preselected, apiKey: '', apiSecret: '', passphrase: '', withdrawalsOff: false })
const showSecret = ref(false)
const busy = ref(false)
const message = reactive({ text: '', ok: false })

watch(() => form.exchangeName, () => {
  form.apiKey = form.apiSecret = form.passphrase = ''
  form.withdrawalsOff = showSecret.value = false
  message.text = ''
})

async function submit() {
  message.text = ''
  if (!form.apiKey.trim() || !form.apiSecret.trim()) {
    message.text = 'Paste both the API key and the API secret.'
    message.ok = false
    return
  }
  if (form.exchangeName === 'WEEX' && !form.passphrase) {
    message.text = 'Enter the passphrase for your WEEX simulation key.'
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
      passphrase: form.passphrase, transfersDisabled: form.withdrawalsOff,
    })
    message.text = `${form.exchangeName} connected.`
    message.ok = true
    form.passphrase = form.apiKey = ''
    form.apiSecret = ''
    form.withdrawalsOff = false
  } catch (error) {
    // The backend explains what is wrong with a key. No explanation means it did not answer.
    message.text = error.data?.detail ? error.message : 'Cannot reach the server. Is the backend running?'
    message.ok = false
  } finally {
    busy.value = false
  }
}

// Disconnecting asks for a second click, on the same row. It deletes the saved key.
const confirmingId = ref(null)
const removingId = ref(null)
const removeError = ref('')

async function remove(item) {
  if (confirmingId.value !== item.id) {
    confirmingId.value = item.id
    removeError.value = ''
    return
  }
  removingId.value = item.id
  try {
    await trading.disconnect(item.id)
    message.text = ''
  } catch (error) {
    removeError.value = error.data?.detail ? error.message : 'Cannot reach the server. Is the backend running?'
  } finally {
    removingId.value = null
    confirmingId.value = null
  }
}

function formatDate(value) {
  return new Date(value).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' })
}

// The API key guide opens by itself the first time each account visits
// this page. "Seen" is remembered per account in this browser, so a new user on
// a shared computer still gets it; the button below reopens it any time.
const GUIDE_SEEN = `sm7x_api_key_guide_seen_${auth.accountId}`
const showGuide = ref(false)

// Opens only when no exchange is connected yet (step 1), once that has loaded.
watch(
  () => trading.loaded,
  (ready) => {
    if (!ready || current.value) return
    let seen = false
    try {
      seen = localStorage.getItem(GUIDE_SEEN) === '1'
    } catch {
      // storage unavailable: show the guide
    }
    if (!seen) showGuide.value = true
  },
  { immediate: true },
)

function closeGuide() {
  showGuide.value = false
  try {
    localStorage.setItem(GUIDE_SEEN, '1')
  } catch {
    // storage unavailable: it will show again next visit
  }
}

const checklist = [
  { title: 'Turn on trading', text: 'Enable read and trade permissions for perpetual futures.' },
  { title: 'Leave withdrawals off', text: 'Never enable Withdrawals or Transfers for a bot key.' },
  { title: 'Copy the secret once', text: 'Most exchanges show the secret a single time, when the key is created.' },
]
</script>

<template>
  <div class="grid lg:grid-cols-3 gap-5 items-start">
    <!-- Connect form -->
    <section class="panel lg:col-span-2">
      <header class="flex flex-wrap items-center justify-between gap-3 px-6 py-4 border-b border-sm-line">
        <h2 class="text-sm font-bold">{{ current ? 'Your exchange' : 'Connect an exchange' }}</h2>
        <p v-if="trading.loaded && !current" class="text-xs text-sm-muted">Step 1 of 2 · then choose your plan</p>
      </header>

      <p v-if="!trading.loaded" role="status" class="p-6 text-sm text-sm-muted">Checking your exchange connection</p>

      <!-- Already connected: show which exchange, and how to change it -->
      <div v-else-if="current" class="p-6 space-y-6">
        <div class="flex items-start gap-4 p-5 rounded-xl border border-sm-teal/40 bg-sm-teal/[0.06]">
          <span class="grid place-items-center w-10 h-10 shrink-0 rounded-full bg-sm-teal text-black">
            <NavIcon name="check" class="w-5 h-5" />
          </span>
          <div class="min-w-0">
            <p class="text-base font-extrabold">{{ current.exchange_name }} is connected</p>
            <p class="mt-1 text-xs text-sm-muted">
              Key ending <span class="font-mono text-gray-300">{{ current.api_key_hint }}</span>
              · connected {{ formatDate(current.created_at) }}
              <template v-if="current.expires_at"> · expires {{ formatDate(current.expires_at) }}</template>
            </p>
          </div>
        </div>

        <div>
          <p class="text-xs font-semibold text-sm-muted mb-2">Exchange</p>
          <div class="grid grid-cols-3 gap-3">
            <div
              v-for="name in trading.supported"
              :key="name"
              class="flex flex-col items-center justify-center h-14 rounded-lg border text-sm font-bold"
              :class="
                name === current.exchange_name
                  ? 'border-sm-teal text-white bg-sm-teal/[0.08]'
                  : 'border-[#1f2723] text-[#56615c] cursor-not-allowed'
              "
              :aria-disabled="name !== current.exchange_name"
            >
              {{ name }}
              <span class="mt-0.5 text-[11px] font-semibold" :class="name === current.exchange_name ? 'text-sm-teal' : ''">
                {{ name === current.exchange_name ? 'Connected' : 'Disconnected' }}
              </span>
            </div>
          </div>
        </div>

        <p class="text-sm text-sm-muted leading-relaxed">
          One exchange can be connected at a time. To use a different key or another exchange, disconnect
          {{ current.exchange_name }} first.
        </p>

        <div class="flex flex-wrap items-center gap-3">
          <RouterLink
            :to="{ name: 'dashboard' }"
            class="inline-flex items-center h-11 px-5 rounded-lg bg-sm-teal hover:bg-teal-300 text-black text-sm font-extrabold transition-colors"
          >
            See balance on Overview
          </RouterLink>
          <button
            v-if="confirmingId === current.id"
            type="button"
            class="h-11 px-3 text-xs font-semibold text-sm-muted hover:text-white cursor-pointer"
            @click="confirmingId = null"
          >
            Cancel
          </button>
          <button
            type="button"
            :disabled="removingId === current.id"
            class="h-11 px-5 rounded-lg border text-sm font-semibold transition-colors cursor-pointer disabled:opacity-60"
            :class="
              confirmingId === current.id
                ? 'border-red-900/60 bg-red-900/25 text-red-200'
                : 'border-sm-line text-sm-muted hover:text-white hover:border-[#35423c]'
            "
            @click="remove(current)"
          >
            {{ confirmingId === current.id ? `Confirm: disconnect ${current.exchange_name}` : `Disconnect ${current.exchange_name}` }}
          </button>
        </div>
        <p v-if="removeError" role="alert" class="text-xs font-semibold text-red-200">{{ removeError }}</p>
      </div>

      <form v-else class="p-6 space-y-6" novalidate @submit.prevent="submit">
        <fieldset :disabled="busy">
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
        <p v-if="form.exchangeName !== 'Bybit'" class="text-xs text-sm-muted">
          {{ form.exchangeName === 'WEEX' ? 'Connect a WEEX simulation futures key.' : 'Connect a BingX account with VST perpetual trading enabled.' }}
        </p>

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
              class="absolute right-1 top-1/2 -translate-y-1/2 h-9 px-3 rounded-md text-xs font-semibold text-sm-muted hover:text-sm-teal cursor-pointer"
              @click="showSecret = !showSecret"
            >
              {{ showSecret ? 'Hide' : 'Show' }}
            </button>
          </div>
        </div>

        <div v-if="form.exchangeName === 'WEEX'">
          <label for="weex_passphrase" class="block text-xs font-semibold text-sm-muted mb-2">Simulation key passphrase</label>
          <input id="weex_passphrase" v-model="form.passphrase" type="password" autocomplete="off" class="field" required />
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
          class="h-12 px-6 rounded-lg bg-sm-teal hover:bg-teal-300 text-black text-sm font-extrabold transition-colors cursor-pointer disabled:opacity-60 disabled:cursor-progress"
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
      <div class="px-6 py-4 border-t border-sm-line">
        <button
          type="button"
          class="w-full h-10 rounded-lg border border-sm-teal/40 text-xs font-bold text-sm-teal hover:bg-sm-teal/10 transition-colors cursor-pointer"
          @click="showGuide = true"
        >
          Watch the 30-second guide
        </button>
        <p class="mt-3 text-xs text-sm-muted">
          Prefer reading?
          <RouterLink :to="{ name: 'help' }" class="font-bold text-sm-teal hover:underline">Open Help</RouterLink>
        </p>
      </div>
    </aside>

    <!-- Plan: step 2, after the exchange is connected (the plan follows its balance) -->
    <section class="panel lg:col-span-3" aria-labelledby="plan-heading">
      <header class="flex flex-wrap items-center justify-between gap-3 px-6 py-4 border-b border-sm-line">
        <h2 id="plan-heading" class="text-sm font-bold">{{ trading.planActive ? 'Your plan' : 'Choose a plan' }}</h2>
        <p v-if="!trading.planActive" class="text-xs text-sm-muted">Step 2 of 2 · then start the bot</p>
      </header>

      <p v-if="!trading.planLoaded" role="status" class="p-6 text-sm text-sm-muted">Checking your plan</p>

      <!-- Active plan -->
      <div v-else-if="trading.planActive" class="p-6 space-y-4">
        <div class="flex items-center gap-4 min-w-0">
          <span class="grid place-items-center w-10 h-10 shrink-0 rounded-full bg-sm-teal text-black">
            <NavIcon name="check" class="w-5 h-5" />
          </span>
          <div class="min-w-0 flex-1">
            <p class="text-base font-extrabold">{{ plan.name }} · active</p>
            <p class="mt-1 text-sm text-gray-300">
              Ends <span class="font-bold text-white">{{ formatUtc(plan.expires_at) }}</span>
              <span class="text-sm-muted"> · {{ formatLocal(plan.expires_at) }} your time · {{ daysLeft(plan.expires_at) }}</span>
            </p>
            <p class="mt-1 text-xs text-sm-muted">
              {{ plan.max_balance ? `The bot trades with up to ${usd(plan.max_balance)} of your balance.` : 'No balance limit.' }}
              When the plan ends the bot stops and closes all open positions.
            </p>
          </div>
        </div>
        <p v-if="account?.over_limit" class="p-3 rounded-lg text-xs font-semibold leading-relaxed border bg-amber-900/20 text-amber-200 border-amber-800/50">
          Your balance is {{ usd(account.equity) }}, and this plan trades with up to {{ usd(plan.max_balance) }} of it.
          When this plan ends, choose a bigger plan to trade with your full balance.
        </p>
      </div>

      <!-- No exchange yet: the plan comes after it -->
      <div v-else-if="!account?.connected" class="p-6">
        <div class="flex flex-col items-center text-center py-8 rounded-xl border border-dashed border-sm-line">
          <span class="grid place-items-center w-11 h-11 rounded-full border border-[#35423c] text-[#56615c]">
            <NavIcon name="lock" class="w-5 h-5" />
          </span>
          <p class="mt-4 text-sm font-semibold">Connect your exchange first</p>
          <p class="mt-1 text-xs text-sm-muted max-w-sm leading-relaxed">
            The bot reads your futures balance and shows the plan for it. Every plan needs at least
            {{ usd(account?.minimum || 1000) }}.
          </p>
        </div>
      </div>

      <!-- Connected, no active plan -->
      <div v-else class="p-6 space-y-5">
        <p v-if="planEnded" class="p-3 rounded-lg text-xs font-semibold leading-relaxed border bg-amber-900/20 text-amber-200 border-amber-800/50">
          Your {{ plan.name }} plan ended on {{ formatUtc(plan.expires_at) }}. The bot was stopped and its positions closed. Choose a plan to trade again.
        </p>

        <div class="flex flex-wrap items-baseline justify-between gap-2">
          <p class="text-sm text-gray-300">
            Futures balance on {{ account.exchange }}:
            <span v-if="account.equity != null" class="font-extrabold text-white">{{ usd(account.equity) }}</span>
            <span v-else class="text-sm-muted">not available</span>
          </p>
          <p class="text-xs text-sm-muted">Minimum for every plan: {{ usd(account.minimum) }}</p>
        </div>
        <p v-if="account.error" role="alert" class="p-3 rounded-lg text-xs font-semibold leading-relaxed border bg-red-900/25 text-red-200 border-red-900/60">
          {{ account.error }}
        </p>
        <p v-else-if="belowMinimum" class="p-3 rounded-lg text-xs font-semibold leading-relaxed border bg-amber-900/20 text-amber-200 border-amber-800/50">
          The bot needs at least {{ usd(account.minimum) }} in your futures account to trade. Add funds, then refresh this page.
        </p>

        <!-- Free first week -->
        <div
          v-if="freeWeek && trading.trialAvailable"
          class="flex flex-col sm:flex-row sm:items-center gap-4 rounded-xl border p-5"
          :class="freeWeek.eligible ? 'border-sm-teal/50 bg-sm-teal/[0.05]' : 'border-sm-line opacity-70'"
        >
          <div class="flex-1 min-w-0">
            <p class="text-base font-extrabold">Free week <span class="ml-1 text-sm-teal">Free</span></p>
            <p class="mt-1 text-xs text-sm-muted leading-relaxed">
              7 days of automated trading on your full balance, once per account.
              <template v-if="freeWeek.eligible"> If you start now it ends {{ formatUtc(freeWeek.ends_at) }}.</template>
            </p>
          </div>
          <button
            type="button"
            :disabled="!freeWeek.eligible || Boolean(subscribing)"
            class="h-10 px-5 rounded-lg text-sm font-extrabold transition-colors bg-sm-teal hover:bg-teal-300 text-black cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
            @click="choosePlan(freeWeek)"
          >
            {{ subscribing === freeWeek.id ? 'Starting' : 'Start free week' }}
          </button>
        </div>

        <!-- Paid plans by balance -->
        <div class="rounded-xl border border-sm-line overflow-hidden">
          <table class="w-full text-sm">
            <thead class="bg-white/[0.02] text-xs text-sm-muted">
              <tr>
                <th scope="col" class="px-3 sm:px-4 py-3 text-left font-semibold">Balance</th>
                <th scope="col" class="px-2 sm:px-4 py-3 text-right font-semibold whitespace-nowrap">1 week</th>
                <th scope="col" class="px-2 sm:px-4 py-3 text-right font-semibold whitespace-nowrap">2 weeks</th>
                <th scope="col" class="px-3 sm:px-4 py-3 text-right font-semibold whitespace-nowrap">1 month</th>
                <th scope="col" class="hidden sm:table-cell px-4 py-3 text-right font-semibold"><span class="sr-only">Status</span></th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in tiers"
                :key="row.tier"
                class="border-t border-sm-line"
                :class="row.recommended ? 'bg-sm-teal/[0.07]' : row.eligible ? '' : 'opacity-50'"
              >
                <td class="px-3 sm:px-4 py-3 font-bold">
                  {{ tierLabel(row.limit) }}
                  <!-- on phones the status sits under the balance instead of in its own column -->
                  <span v-if="row.recommended" class="sm:hidden mt-1 block w-fit whitespace-nowrap px-2 py-0.5 rounded-full bg-sm-teal text-black text-xs">Your plan</span>
                  <span v-else-if="!row.eligible && account.equity != null && !belowMinimum" class="sm:hidden mt-0.5 block text-xs font-normal text-sm-muted">{{ notYourTier(row) }}</span>
                </td>
                <td
                  v-for="period in ['week', '2weeks', 'month']"
                  :key="period"
                  class="py-2 text-right font-extrabold"
                  :class="period === 'month' ? 'px-2 sm:px-3' : 'px-1 sm:px-3'"
                >
                  <button
                    v-if="row[period] && row.eligible && canChoose"
                    type="button"
                    :disabled="Boolean(subscribing)"
                    :aria-label="`Choose ${row[period].name}, ${row[period].price}`"
                    :aria-pressed="selected?.id === row[period].id"
                    class="min-w-[3.25rem] px-2 py-1 rounded-md border transition-colors cursor-pointer disabled:cursor-wait"
                    :class="selected?.id === row[period].id
                      ? 'bg-sm-teal border-sm-teal text-black'
                      : 'border-sm-line hover:border-sm-teal hover:text-sm-teal'"
                    @click="selected = row[period]"
                  >
                    {{ row[period].price }}
                  </button>
                  <span v-else class="inline-block px-2 py-1">{{ row[period]?.price }}</span>
                </td>
                <td class="hidden sm:table-cell px-4 py-3 text-right text-xs">
                  <span v-if="row.recommended" class="px-2 py-0.5 rounded-full bg-sm-teal text-black font-bold">Your plan</span>
                  <span v-else-if="!row.eligible && account.equity != null && !belowMinimum" class="text-sm-muted">{{ notYourTier(row) }}</span>
                </td>
              </tr>
            </tbody>
          </table>
          <!-- Always shown once the balance fits a plan, so users see how to activate one -->
          <div
            v-if="canChoose"
            class="flex flex-col sm:flex-row sm:items-center gap-4 px-4 sm:px-5 py-5 border-t-2 border-sm-teal/60 bg-sm-teal/[0.08]"
          >
            <div class="flex-1 min-w-0">
              <template v-if="selected">
                <p class="text-xs font-bold text-sm-teal">Selected plan</p>
                <p class="mt-0.5 text-base font-extrabold">{{ selected.name }} · {{ selected.price }}</p>
                <p class="mt-0.5 text-xs text-gray-300">Activate it now and it ends {{ formatUtc(selected.ends_at) }}. Then start the bot on the Bot page.</p>
              </template>
              <template v-else>
                <p class="text-base font-extrabold">Choose a plan above</p>
                <p class="mt-0.5 text-xs text-gray-300">Tap a price in the table, then activate it.</p>
              </template>
            </div>
            <button
              type="button"
              :disabled="!selected || Boolean(subscribing)"
              class="h-12 px-7 rounded-xl text-base font-extrabold transition-colors bg-sm-teal hover:bg-teal-300 text-black cursor-pointer shadow-[0_0_24px_rgba(45,212,191,0.35)] disabled:opacity-40 disabled:shadow-none disabled:cursor-not-allowed"
              @click="choosePlan(selected)"
            >
              {{ selected && subscribing === selected.id ? 'Activating' : 'Activate plan' }}
            </button>
          </div>
          <p class="px-4 py-3 border-t border-sm-line text-xs text-sm-muted leading-relaxed">
            Tap a price to change the plan length. Each plan trades with up to its balance limit.
          </p>
        </div>
      </div>

      <p
        v-if="planMessage.text"
        :role="planMessage.ok ? 'status' : 'alert'"
        class="mx-6 mb-6 p-3 rounded-lg text-xs font-semibold leading-relaxed border"
        :class="planMessage.ok ? 'bg-sm-teal/10 text-sm-teal border-sm-teal/30' : 'bg-red-900/25 text-red-200 border-red-900/60'"
      >
        {{ planMessage.text }}
      </p>
    </section>


    <Teleport to="body">
      <ApiKeyGuideModal v-if="showGuide" :exchange="current?.exchange_name" @close="closeGuide" />
    </Teleport>
  </div>
</template>
