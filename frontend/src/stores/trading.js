import { defineStore } from 'pinia'
import { api } from '@/services/api'

// Exchanges and bot state for the logged-in user.
// The backend for this is the next build step; until then the list is empty,
// the bot is off, and connect() gets "not found" from the server.
export const useTradingStore = defineStore('trading', {
  state: () => ({
    supported: ['Bybit', 'WEEX', 'BingX'],
    exchanges: [], // connected exchanges: [{ id, exchange_name, api_key_hint }]
    botRunning: false,
  }),
  getters: {
    hasExchange: (state) => state.exchanges.length > 0,
    isConnected: (state) => (name) => state.exchanges.some((item) => item.exchange_name === name),
  },
  actions: {
    async connect({ exchangeName, apiKey, apiSecret }) {
      const saved = await api.post('/exchanges', {
        exchange_name: exchangeName,
        api_key: apiKey,
        api_secret: apiSecret,
      })
      if (saved) this.exchanges.push(saved)
      return saved
    },
    reset() {
      this.exchanges = []
      this.botRunning = false
    },
  },
})
