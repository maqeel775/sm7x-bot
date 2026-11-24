<script setup>
import { defineAsyncComponent } from 'vue'
import LoginView from './LoginView.vue'
import { useAuthStore } from '@/stores/auth'

// https://bot.sm7x.com/ is both doors: logged-out visitors get the login page,
// logged-in users get the app with the Overview page.
const AppLayout = defineAsyncComponent(() => import('../layouts/AppLayout.vue'))
const auth = useAuthStore()
</script>

<template>
  <AppLayout v-if="auth.isLoggedIn" />
  <LoginView v-else />
</template>
