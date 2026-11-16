import { defineStore } from 'pinia'
import { api } from '@/services/api'

// Exchanges and bot state for the logged-in user.
// Exchange connections are saved by the backend (/api/exchanges). The bot
// engine is the next build step; until then the bot is off.
export const useTradingStore = defineStore('trading', {
  state: () => ({
    supported: ['Bybit', 'WEEX', 'BingX'],
    // Connected exchanges: [{ id, exchange_name, api_key_hint, expires_at, verified_at, created_at }]
    exchanges: [],
    botRunning: false,
  }),
  getters: {
    hasExchange: (state) => state.exchanges.length > 0,
    isConnected: (state) => (name) => state.exchanges.some((item) => item.exchange_name === name),
  },
  actions: {
    // Runs when the app frame opens: which exchanges has this user connected?
    async load() {
      this.exchanges = (await api.get('/exchanges')) || []
    },
    // The backend checks the key with the exchange before saving it.
    // Connecting an exchange again replaces its saved key.
    async connect({ exchangeName, apiKey, apiSecret }) {
      const saved = await api.post('/exchanges', {
        exchange_name: exchangeName,
        api_key: apiKey,
        api_secret: apiSecret,
      })
      if (saved) {
        this.exchanges = [...this.exchanges.filter((item) => item.id !== saved.id), saved]
      }
      return saved
    },
    async disconnect(id) {
      await api.delete(`/exchanges/${id}`)
      this.exchanges = this.exchanges.filter((item) => item.id !== id)
    },
    reset() {
      this.exchanges = []
      this.botRunning = false
    },
  },
})
