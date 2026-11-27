import { shallowRef } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import HomeView from '../views/HomeView.vue'
import { useAuthStore } from '@/stores/auth'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      // The site root is both the login page (logged out) and the app (logged in).
      // Add ?mode=signup to open on "Create account". Each child below is one
      // page inside the app frame (AppLayout: sidebar and page title).
      path: '/',
      component: HomeView,
      children: [
        {
          path: '',
          name: 'dashboard',
          component: () => import('../views/app/OverviewView.vue'),
          meta: { title: 'Overview' },
        },
        {
          path: 'exchanges',
          name: 'exchanges',
          component: () => import('../views/app/ExchangesView.vue'),
          meta: { requiresAuth: true, title: 'Exchanges', subtitle: 'Connect the exchange account your bot trades on.' },
        },
        {
          path: 'bot',
          name: 'bot',
          component: () => import('../views/app/BotView.vue'),
          meta: { requiresAuth: true, title: 'Bot', subtitle: 'Start and stop automated trading.' },
        },
        {
          path: 'trades',
          name: 'trades',
          component: () => import('../views/app/TradesView.vue'),
          meta: { requiresAuth: true, title: 'Trades', subtitle: 'Everything your bot has traded.' },
        },
        {
          path: 'help',
          name: 'help',
          component: () => import('../views/app/HelpView.vue'),
          meta: { requiresAuth: true, title: 'Help', subtitle: 'API key setup, how the bot trades, common questions and the risk warning.' },
        },
      ],
    },
    {
      // Old addresses (bookmarks, links on sm7x.com): /dashboard/... → /...
      path: '/dashboard/:rest(.*)*',
      redirect: (to) => ({ path: `/${[].concat(to.params.rest || []).join('/')}`, query: to.query, hash: to.hash }),
    },
    {
      // Developer page: shows whether frontend, backend and database are connected.
      path: '/setup',
      name: 'setup',
      component: () => import('../views/SetupView.vue'),
    },
    {
      // Any other address goes back to the start.
      path: '/:pathMatch(.*)*',
      redirect: () => ({ path: '/' }),
    },
  ],
  scrollBehavior(to) {
    if (to.hash) return { el: to.hash, behavior: 'smooth' }
    return { top: 0 }
  },
})

// Before every page change: find out who is logged in (once), then send
// logged-out users from app pages to the site root, where they can log in.
router.beforeEach(async (to) => {
  const auth = useAuthStore()
  if (!auth.ready) await auth.restore()

  if (to.meta.requiresAuth && !auth.isLoggedIn) return { path: '/' }
  return true
})

// Tabs older than the retained builds can still request a removed lazy route.
export const navigationRetryUrl = shallowRef(null)
const recoveryKey = 'sm7x-route-recovery'
router.onError((error, to) => {
  if (!/dynamically imported module|importing a module script|module script failed|unable to preload css|loading (css )?chunk/i.test(error.message)) return
  const target = new URL(router.resolve(to).href, window.location.origin)
  if (target.origin !== window.location.origin) return
  navigationRetryUrl.value = target.href
  if (!navigator.onLine) return
  try {
    if (sessionStorage.getItem(recoveryKey) === target.href) return
    sessionStorage.setItem(recoveryKey, target.href)
  } catch {
    return
  }
  window.location.assign(target.href)
})
router.afterEach((_to, _from, failure) => {
  if (failure) return
  navigationRetryUrl.value = null
  try { sessionStorage.removeItem(recoveryKey) } catch { /* Storage is optional. */ }
})

export default router
