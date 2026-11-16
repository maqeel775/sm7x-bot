import { defineStore } from 'pinia'
import { api } from '@/services/api'

// Tracks whether the backend and database are reachable.
export const useSystemStore = defineStore('system', {
  state: () => ({
    checking: false,
    backend: 'unknown', // 'ok' | 'down' | 'unknown'
    database: 'unknown', // 'ok' | 'down' | 'unknown'
    detail: '',
  }),
  actions: {
    async check() {
      this.checking = true
      this.detail = ''
      try {
        const data = await api.get('/health')
        this.backend = 'ok'
        this.database = data.database === 'ok' ? 'ok' : 'down'
        this.detail = data.database_error || ''
      } catch (err) {
        if (err.status === 503 && err.data) {
          // Backend answered, but it cannot reach PostgreSQL.
          this.backend = 'ok'
          this.database = 'down'
          this.detail = err.data.database_error || ''
        } else {
          this.backend = 'down'
          this.database = 'unknown'
          this.detail = 'Backend is not answering on port 8000.'
        }
      } finally {
        this.checking = false
      }
    },
  },
})
