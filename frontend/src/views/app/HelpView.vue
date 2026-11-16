<script setup>
import { apiKeySteps, faqs } from '@/content/help'
import { riskPoints } from '@/content/risk'
</script>

<template>
  <div class="space-y-5">
    <section class="panel">
      <header class="px-6 py-4 border-b border-sm-line">
        <h2 class="text-sm font-bold">Set up your API key</h2>
      </header>
      <ol class="grid md:grid-cols-3">
        <li
          v-for="(step, index) in apiKeySteps"
          :key="step.title"
          class="p-6 border-sm-line max-md:border-b max-md:last:border-b-0 md:border-r md:last:border-r-0"
        >
          <span
            class="grid place-items-center w-7 h-7 rounded-full border border-sm-teal/50 text-sm-teal text-xs font-extrabold"
          >
            {{ index + 1 }}
          </span>
          <h3 class="mt-4 text-sm font-bold">{{ step.title }}</h3>
          <p class="mt-2 text-sm text-sm-muted leading-relaxed">{{ step.text }}</p>
        </li>
      </ol>
    </section>

    <section class="panel">
      <header class="px-6 py-4 border-b border-sm-line">
        <h2 class="text-sm font-bold">Common questions</h2>
      </header>
      <div class="divide-y divide-sm-line">
        <details v-for="faq in faqs" :key="faq.question" class="group">
          <summary class="flex items-center justify-between gap-4 px-6 py-4 text-sm font-semibold cursor-pointer list-none">
            {{ faq.question }}
            <span class="text-sm-teal text-lg leading-none transition-transform group-open:rotate-45" aria-hidden="true">+</span>
          </summary>
          <p class="px-6 pb-5 text-sm text-sm-muted leading-relaxed max-w-3xl">{{ faq.answer }}</p>
        </details>
      </div>
    </section>

    <section id="risk" class="rounded-xl border border-red-900/40 bg-red-950/20">
      <header class="px-6 py-4 border-b border-red-900/40">
        <h2 class="text-sm font-bold text-red-300">Risk warning</h2>
      </header>
      <div class="p-6 space-y-3 text-sm text-gray-400 leading-relaxed max-w-4xl">
        <p v-for="point in riskPoints" :key="point.title">
          <strong class="text-white font-semibold">{{ point.title }}</strong> {{ point.text }}
        </p>
      </div>
    </section>
  </div>
</template>
