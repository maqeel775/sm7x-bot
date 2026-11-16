import { defineStore } from 'pinia'
import { api } from '@/services/api'

// Accounts and who is logged in.
// The login itself lives in an httpOnly cookie set by the backend, so this
// store never sees or stores a password or token. It only holds the user's details.
// Remembers, for this browser tab, that the risk warning is still waiting to be
// accepted, so reloading the page does not skip it.
const RISK_PENDING = 'sm7x_risk_pending'

function readRiskPending() {
  try {
    return sessionStorage.getItem(RISK_PENDING) === '1'
  } catch {
    return false
  }
}

function writeRiskPending(pending) {
  try {
    if (pending) sessionStorage.setItem(RISK_PENDING, '1')
    else sessionStorage.removeItem(RISK_PENDING)
  } catch {
    // storage unavailable: the warning still shows for this page load
  }
}

export const useAuthStore = defineStore('auth', {
  state: () => ({
    user: null, // { account_id, name, email, created_at }
    ready: false, // true once we have asked the backend who is logged in
    riskWarningPending: readRiskPending(), // true from login until the warning is accepted
  }),
  getters: {
    isLoggedIn: (state) => state.user !== null,
    displayName: (state) => (state.user ? state.user.name || state.user.email : ''),
    accountId: (state) => (state.user ? state.user.account_id : ''),
  },
  actions: {
    // Runs once when the app opens: is there still a valid login cookie?
    async restore() {
      try {
        this.user = await api.get('/auth/me')
      } catch {
        this.user = null
      } finally {
        this.ready = true
      }
    },
    // Creates the account. Returns { account_id, name, email, created_at }.
    async register({ name, email, password }) {
      return api.post('/auth/register', { name, email, password })
    },
    async login({ email, password }) {
      this.user = await api.post('/auth/login', { email, password })
      this.ready = true
      // Every login shows the risk warning once.
      this.riskWarningPending = true
      writeRiskPending(true)
    },
    async logout() {
      try {
        await api.post('/auth/logout')
      } finally {
        this.user = null
        this.riskWarningPending = false
        writeRiskPending(false)
      }
    },
    acceptRiskWarning() {
      this.riskWarningPending = false
      writeRiskPending(false)
    },
  },
})
