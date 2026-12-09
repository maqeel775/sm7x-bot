import { defineStore } from 'pinia'
import { api } from '@/services/api'

// Exchanges and bot state for the logged-in user.
// The bot itself runs in the backend worker; this store asks for its status and
// tells it to start or stop.
export const useTradingStore = defineStore('trading', {
  state: () => ({
    supported: ['Bybit', 'WEEX', 'BingX'],
    // Connected exchanges: [{ id, exchange_name, api_key_hint, expires_at, verified_at, created_at }]
    exchanges: [],
    loaded: false, // true once the backend has said which exchange (if any) is connected
    // Live figures per connection id: { account, balance, positions, profit_today, trades_today, notes, updated_at }
    summaries: {},
    // From /api/bot: { status, rules, today, open_trades, events, telegram, network, last_error, ... }
    bot: null,
    // From /api/subscription. plans: [{ id, name, days, price, usd, max_balance, trial, tier, period,
    //   available, eligible, recommended, ends_at }]
    // subscription: { plan, name, max_balance, started_at, expires_at, active } or null
    // account: { connected, exchange, equity, error, minimum, recommended_tier, over_limit }
    plans: [],
    subscription: null,
    account: null,
    trialAvailable: false,
    planLoaded: false,
  }),
  getters: {
    hasExchange: (state) => state.exchanges.length > 0,
    planActive: (state) => Boolean(state.subscription && state.subscription.active),
    botRunning: (state) => Boolean(state.bot && ['running', 'stopping'].includes(state.bot.status)),
    isConnected: (state) => (name) => state.exchanges.some((item) => item.exchange_name === name),
  },
  actions: {
    // Runs when the app frame opens: which exchanges has this user connected?
    async load() {
      try {
        this.exchanges = (await api.get('/exchanges')) || []
      } finally {
        this.loaded = true
      }
    },
    // The backend checks the key with the exchange before saving it.
    // One exchange per user: the backend refuses a second connection.
    async connect({ exchangeName, apiKey, apiSecret, passphrase, transfersDisabled }) {
      const saved = await api.post('/exchanges', {
        exchange_name: exchangeName,
        api_key: apiKey,
        api_secret: apiSecret,
        ...(exchangeName === 'WEEX' ? { passphrase, transfers_disabled: transfersDisabled } : {}),
      })
      if (saved) {
        this.exchanges = [...this.exchanges.filter((item) => item.id !== saved.id), saved]
        this.loadSubscription().catch(() => {}) // the plans follow the balance just connected
      }
      return saved
    },
    // The server defines "today" from 00:00 UTC, independent of browser location.
    async loadSummary(id) {
      const summary = await api.get(`/exchanges/${id}/summary`)
      this.summaries = { ...this.summaries, [id]: summary }
      return summary
    },
    async disconnect(id) {
      await api.delete(`/exchanges/${id}`)
      this.exchanges = this.exchanges.filter((item) => item.id !== id)
      const { [id]: _removed, ...rest } = this.summaries
      this.summaries = rest
      this.loadSubscription().catch(() => {})
    },
    async loadSubscription() {
      try {
        this.applySubscription(await api.get('/subscription'))
      } finally {
        this.planLoaded = true
      }
    },
    applySubscription(data) {
      this.plans = data.plans || []
      this.subscription = data.subscription
      this.account = data.account || null
      this.trialAvailable = Boolean(data.trial_available)
    },
    // Activates a plan: the free week or, with no payment yet, a paid plan (owner, 9 Dec 2026).
    async subscribe(plan) {
      this.applySubscription(await api.post('/subscription', { plan }))
      return this.subscription
    },
    async loadBot() {
      this.bot = await api.get('/bot')
      return this.bot
    },
    async startBot() {
      await api.post('/bot/start')
      return this.loadBot()
    },
    // closePositions: close open positions now, instead of letting them finish.
    async stopBot(closePositions = false) {
      await api.post('/bot/stop', { close_positions: closePositions })
      return this.loadBot()
    },
    async loadTrades() {
      return (await api.get('/trades')) || []
    },
    async loadDailyTrades(day = '', offset = 0, limit = 100) {
      const params = new URLSearchParams({ offset: String(offset), limit: String(limit) })
      if (day) params.set('day', day)
      return api.get(`/trades/daily?${params}`)
    },
    async loadTradeReport(period = 'today', dateFrom = '', dateTo = '', offset = 0) {
      const params = new URLSearchParams({ period, offset: String(offset), limit: '25' })
      if (period === 'custom') {
        params.set('date_from', dateFrom)
        params.set('date_to', dateTo)
      }
      return api.get(`/trades/report?${params}`)
    },
    async linkTelegram() {
      return api.post('/telegram/link')
    },
    async unlinkTelegram() {
      await api.delete('/telegram')
      return this.loadBot()
    },
    reset() {
      this.exchanges = []
      this.loaded = false
      this.summaries = {}
      this.bot = null
      this.plans = []
      this.subscription = null
      this.account = null
      this.trialAvailable = false
      this.planLoaded = false
    },
  },
})
