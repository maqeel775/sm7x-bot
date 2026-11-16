import { defineStore } from 'pinia'
import { api } from '@/services/api'

// Accounts and who is logged in.
// The login itself lives in an httpOnly cookie set by the backend, so this
// store never sees or stores a password or token. It only holds the user's details.
export const useAuthStore = defineStore('auth', {
  state: () => ({
    user: null, // { account_id, name, email, created_at }
    ready: false, // true once we have asked the backend who is logged in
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
    },
    async logout() {
      try {
        await api.post('/auth/logout')
      } finally {
        this.user = null
      }
    },
  },
})
