<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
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

const menu = ref(null)
function closeMenu() {
  if (menu.value) menu.value.open = false
}
function closeIfOutside(target) {
  if (menu.value?.open && !menu.value.contains(target)) closeMenu()
}
function onPointerDown(event) {
  closeIfOutside(event.target)
}
function escapeMenu() {
  closeMenu()
  menu.value?.querySelector('summary')?.focus()
}
watch(() => route.fullPath, closeMenu)
onMounted(() => document.addEventListener('pointerdown', onPointerDown))
onBeforeUnmount(() => document.removeEventListener('pointerdown', onPointerDown))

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
        class="mobile-head lg:hidden sticky top-0 z-30 flex items-center justify-between h-16 px-5 border-b border-sm-line bg-sm-black/90 backdrop-blur-md"
      >
        <BrandLogo />
        <details ref="menu" class="mobile-menu relative" @keydown.esc="escapeMenu" @focusout="closeIfOutside($event.relatedTarget)">
          <summary class="flex min-h-11 cursor-pointer items-center gap-2 rounded-lg border border-sm-line px-3 text-sm font-semibold">
            <NavIcon name="menu" class="size-5 text-sm-teal" />
            Menu
          </summary>
          <nav aria-label="Dashboard menu" class="absolute right-0 top-full mt-2 w-56 overflow-y-auto rounded-xl border border-sm-line bg-sm-panel p-2 shadow-xl">
            <RouterLink v-for="item in nav" :key="item.name" :to="{ name: item.name }"
              class="flex min-h-11 items-center gap-3 rounded-lg px-3 text-sm font-semibold"
              :class="route.name === item.name ? 'bg-sm-teal/10 text-sm-teal' : 'text-white'"
              :aria-current="route.name === item.name ? 'page' : undefined" @click="closeMenu">
              <NavIcon :name="item.icon" class="size-5" />{{ item.label }}
            </RouterLink>
            <button class="mt-1 flex min-h-11 w-full items-center gap-3 border-t border-sm-line px-3 text-sm text-sm-muted" type="button" @click="logout">
              <NavIcon name="logout" class="size-5" />Log out
            </button>
          </nav>
        </details>
      </header>

      <main class="dashboard-canvas flex-1 px-5 lg:px-10 pt-5 sm:pt-6 lg:pt-9 pb-28 lg:pb-12">
        <div class="mx-auto max-w-6xl">
          <div class="mb-5 grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 lg:mb-8">
            <h1 class="text-2xl lg:text-[1.75rem] font-extrabold tracking-tight">{{ route.meta.title }}</h1>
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
            <p v-if="route.meta.subtitle" class="col-span-2 mt-1 text-sm leading-relaxed text-sm-muted">{{ route.meta.subtitle }}</p>
          </div>

          <RouterView />
        </div>
      </main>
    </div>

    <!-- Bottom tabs (mobile) -->
    <nav
      class="mobile-tabs lg:hidden fixed bottom-0 inset-x-0 z-30 grid grid-cols-5 border-t border-sm-line bg-sm-side/95 backdrop-blur-md"
      aria-label="Main"
    >
      <RouterLink
        v-for="item in nav"
        :key="item.name"
        :to="{ name: item.name }"
        class="flex min-h-14 flex-col items-center justify-center gap-1 text-[11px] leading-tight transition-colors focus-visible:outline-offset-[-3px]"
        :class="route.name === item.name ? 'font-bold text-sm-teal' : 'font-medium text-sm-muted'"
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
.mobile-menu summary::-webkit-details-marker { display: none; }
.mobile-menu nav { max-height: calc(100dvh - 9rem - env(safe-area-inset-bottom)); }
.mobile-tabs { padding-bottom: env(safe-area-inset-bottom); }
@media (max-width: 63.999rem) {
  .mobile-head { height: calc(4rem + env(safe-area-inset-top)); padding-top: env(safe-area-inset-top); }
  .dashboard-canvas { padding-bottom: calc(5rem + env(safe-area-inset-bottom)); }
  .mobile-head, .mobile-tabs, .dashboard-canvas {
    padding-left: max(var(--gutter), env(safe-area-inset-left));
    padding-right: max(var(--gutter), env(safe-area-inset-right));
  }
  .mobile-head, .dashboard-canvas { --gutter: 1rem; }
  .mobile-tabs { --gutter: 0px; }
}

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
  width: min(80vw, 540px);
  aspect-ratio: 1080 / 390;
  background: url("@/assets/earth-brand-horizon.webp") bottom right / contain no-repeat;
  mask-image: linear-gradient(to right, transparent, black 30%);
  opacity: .72;
}
@media (max-width: 700px) {
  .dashboard-canvas::before { width: 90vw; opacity: .48; }
}
@media print { .dashboard-canvas::before { display: none; } }
</style>
