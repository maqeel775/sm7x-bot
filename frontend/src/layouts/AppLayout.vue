<script setup>
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { useTradingStore } from '@/stores/trading'
import BrandLogo from '@/components/BrandLogo.vue'
import NavIcon from '@/components/app/NavIcon.vue'
import RiskWarningModal from '@/components/app/RiskWarningModal.vue'

// The frame around every page after login: sidebar, page title, bot status.
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const trading = useTradingStore()

// Load this user's connected exchanges once, for every page in the frame.
onMounted(() => {
  trading.load().catch(() => {})
  trading.loadBot().catch(() => {})
})

const nav = [
  { name: 'dashboard', label: 'Overview', icon: 'overview' },
  { name: 'exchanges', label: 'Exchanges', icon: 'exchanges' },
  { name: 'bot', label: 'Bot', icon: 'bot' },
  { name: 'trades', label: 'Trades', icon: 'trades' },
  { name: 'help', label: 'Help', icon: 'help' },
]

const initials = computed(() =>
  auth.displayName
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((word) => word[0].toUpperCase())
    .join(''),
)

async function logout() {
  await auth.logout()
  trading.reset()
  router.push({ name: 'login' })
}
</script>

<template>
  <div class="min-h-screen bg-sm-black text-white font-sans lg:grid lg:grid-cols-[16rem_minmax(0,1fr)]">
    <!-- Sidebar (desktop) -->
    <aside class="hidden lg:flex flex-col sticky top-0 h-screen border-r border-sm-line bg-sm-side">
      <div class="px-5 pt-7 pb-6">
        <BrandLogo />
      </div>

      <nav class="flex-1 px-3 space-y-1" aria-label="Main">
        <RouterLink
          v-for="item in nav"
          :key="item.name"
          :to="{ name: item.name }"
          class="relative flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-semibold transition-colors"
          :class="
            route.name === item.name
              ? 'bg-white/[0.06] text-white'
              : 'text-sm-muted hover:text-white hover:bg-white/[0.03]'
          "
          :aria-current="route.name === item.name ? 'page' : undefined"
        >
          <span
            v-if="route.name === item.name"
            class="absolute left-0 top-2 bottom-2 w-[3px] rounded-full bg-sm-teal"
          ></span>
          <NavIcon :name="item.icon" class="w-5 h-5 shrink-0" :class="route.name === item.name ? 'text-sm-teal' : ''" />
          {{ item.label }}
        </RouterLink>
      </nav>

      <div class="border-t border-sm-line p-4">
        <div class="flex items-center gap-3">
          <div
            class="grid place-items-center w-9 h-9 shrink-0 rounded-full bg-sm-teal/15 text-sm-teal text-xs font-extrabold"
            aria-hidden="true"
          >
            {{ initials }}
          </div>
          <div class="min-w-0">
            <p class="text-sm font-semibold truncate">{{ auth.displayName }}</p>
            <p class="text-xs text-sm-muted font-mono truncate">{{ auth.accountId }}</p>
          </div>
        </div>
        <button
          type="button"
          class="mt-4 w-full flex items-center justify-center gap-2 h-9 rounded-lg border border-sm-line text-xs font-semibold text-sm-muted hover:text-white hover:border-[#35423c] transition-colors cursor-pointer"
          @click="logout"
        >
          <NavIcon name="logout" class="w-4 h-4" />
          Log out
        </button>
      </div>
    </aside>

    <div class="min-w-0 flex flex-col min-h-screen">
      <!-- Top bar (mobile) -->
      <header
        class="lg:hidden sticky top-0 z-30 flex items-center justify-between h-16 px-5 border-b border-sm-line bg-sm-black/90 backdrop-blur-md"
      >
        <BrandLogo />
        <button
          type="button"
          class="flex items-center gap-2 h-9 px-3 rounded-lg border border-sm-line text-xs font-semibold text-sm-muted cursor-pointer"
          @click="logout"
        >
          <NavIcon name="logout" class="w-4 h-4" />
          Log out
        </button>
      </header>

      <main class="dashboard-canvas flex-1 px-5 lg:px-10 pt-6 lg:pt-9 pb-28 lg:pb-12">
        <div class="mx-auto max-w-6xl">
          <div class="flex flex-wrap items-center justify-between gap-3 mb-6 lg:mb-8">
            <div>
              <h1 class="text-2xl lg:text-[1.75rem] font-extrabold tracking-tight">{{ route.meta.title }}</h1>
              <p v-if="route.meta.subtitle" class="mt-1 text-sm text-sm-muted">{{ route.meta.subtitle }}</p>
            </div>
            <RouterLink
              :to="{ name: 'bot' }"
              class="flex items-center gap-2 h-9 px-3.5 rounded-full border text-xs font-semibold transition-colors"
              :class="
                trading.botRunning
                  ? 'border-sm-teal/40 text-sm-teal bg-sm-teal/10'
                  : 'border-sm-line text-sm-muted hover:text-white'
              "
            >
              <span class="w-2 h-2 rounded-full" :class="trading.botRunning ? 'bg-sm-teal' : 'bg-[#56615c]'"></span>
              {{ trading.botRunning ? 'Bot running' : 'Bot off' }}
            </RouterLink>
          </div>

          <RouterView />
        </div>
      </main>
    </div>

    <!-- Bottom tabs (mobile) -->
    <nav
      class="lg:hidden fixed bottom-0 inset-x-0 z-30 grid grid-cols-5 border-t border-sm-line bg-sm-side/95 backdrop-blur-md"
      aria-label="Main"
    >
      <RouterLink
        v-for="item in nav"
        :key="item.name"
        :to="{ name: item.name }"
        class="flex flex-col items-center gap-1 py-2.5 text-[11px] font-semibold"
        :class="route.name === item.name ? 'text-sm-teal' : 'text-sm-muted'"
        :aria-current="route.name === item.name ? 'page' : undefined"
      >
        <NavIcon :name="item.icon" class="w-5 h-5" />
        {{ item.label }}
      </RouterLink>
    </nav>

    <!-- Risk warning, after every login -->
    <RiskWarningModal v-if="auth.riskWarningPending" @accept="auth.acceptRiskWarning()" @logout="logout" />
  </div>
</template>

<style scoped>
.dashboard-canvas {
  position: relative;
  isolation: isolate;
}
.dashboard-canvas::before {
  content: "";
  position: fixed;
  z-index: -1;
  pointer-events: none;
  right: 0;
  bottom: 0;
  width: min(calc(100vw - 16rem), 1100px);
  height: min(56vh, 560px);
  background: url('@/assets/earth-starlight.webp') center 65% / 100% auto no-repeat;
  mask-image: linear-gradient(to right, transparent, black 24%), linear-gradient(to bottom, transparent, black 28%);
  mask-composite: intersect;
  opacity: .56;
}
@media (max-width: 1023px) {
  .dashboard-canvas::before { width: 100%; height: 42vh; opacity: .42; }
}
@media print { .dashboard-canvas::before { display: none; } }
</style>
