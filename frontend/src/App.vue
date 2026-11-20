<script setup>
import { RouterView } from 'vue-router'
import { navigationRetryUrl } from './router'
</script>

<template>
  <div v-if="navigationRetryUrl" role="alert" class="fixed top-4 inset-x-4 z-50 mx-auto max-w-md rounded-lg border border-sm-line bg-sm-panel p-4 text-sm text-white shadow-xl">
    This page could not load.
    <a :href="navigationRetryUrl" class="ml-1 font-semibold text-sm-teal underline">Try again</a>
  </div>
  <RouterView />
</template>
