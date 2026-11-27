<script setup>
import { computed, ref } from 'vue'
import { apiKeySteps, faqCategories, faqs, protections, strategies } from '@/content/help'
import { riskPoints } from '@/content/risk'
import NavIcon from '@/components/app/NavIcon.vue'

const query = ref('')
const category = ref('all')

const sections = [
  { id: 'setup', label: 'API key setup' },
  { id: 'how-it-trades', label: 'How the bot trades' },
  { id: 'faq', label: 'Questions' },
  { id: 'risk', label: 'Risk warning' },
]

const words = computed(() => query.value.trim().toLowerCase().split(/\s+/).filter(Boolean))
const matches = (faq) => words.value.every((word) => `${faq.question} ${faq.answer}`.toLowerCase().includes(word))
const counts = computed(() =>
  Object.fromEntries(faqCategories.map((c) => [c.id, faqs.filter((f) => f.category === c.id && matches(f)).length])),
)
const visible = computed(() => faqs.filter((f) => (category.value === 'all' || f.category === category.value) && matches(f)))
const groups = computed(() =>
  faqCategories
    .map((c) => ({ ...c, items: visible.value.filter((f) => f.category === c.id) }))
    .filter((g) => g.items.length),
)

function clearFilters() {
  query.value = ''
  category.value = 'all'
}
</script>

<template>
  <div class="space-y-5">
    <!-- Search and quick links -->
    <section class="panel p-5 sm:p-6">
      <label for="help-search" class="text-sm font-bold">How can we help?</label>
      <div class="relative mt-3">
        <svg class="absolute left-3.5 top-1/2 -translate-y-1/2 w-4 h-4 text-sm-muted" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
          <circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" stroke-linecap="round" />
        </svg>
        <input
          id="help-search"
          v-model="query"
          type="search"
          autocomplete="off"
          placeholder="Search: stop loss, funding, Telegram…"
          class="field w-full pl-10"
          @input="category = 'all'"
        />
      </div>
      <nav class="mt-4 flex flex-wrap gap-2" aria-label="Help sections">
        <a
          v-for="section in sections"
          :key="section.id"
          :href="`#${section.id}`"
          class="rounded-full border border-sm-line px-3 py-1.5 text-xs font-semibold text-sm-muted hover:text-white hover:border-[#35423c] transition-colors"
        >
          {{ section.label }}
        </a>
      </nav>
    </section>

    <!-- API key -->
    <section id="setup" class="panel scroll-mt-5">
      <header class="flex flex-wrap items-center justify-between gap-3 px-6 py-4 border-b border-sm-line">
        <h2 class="text-sm font-bold">Set up your API key</h2>
        <RouterLink :to="{ name: 'exchanges' }" class="text-xs font-bold text-sm-teal hover:underline">Go to Exchanges</RouterLink>
      </header>
      <ol class="grid md:grid-cols-3">
        <li
          v-for="(step, index) in apiKeySteps"
          :key="step.title"
          class="p-6 border-sm-line max-md:border-b max-md:last:border-b-0 md:border-r md:last:border-r-0"
        >
          <span class="grid place-items-center w-7 h-7 rounded-full border border-sm-teal/50 text-sm-teal text-xs font-extrabold">
            {{ index + 1 }}
          </span>
          <h3 class="mt-4 text-sm font-bold">{{ step.title }}</h3>
          <p class="mt-2 text-sm text-sm-muted leading-relaxed">{{ step.text }}</p>
        </li>
      </ol>
      <p class="flex items-start gap-2 px-6 py-4 border-t border-sm-line text-xs text-sm-muted leading-relaxed">
        <NavIcon name="shield" class="w-4 h-4 shrink-0 text-sm-teal mt-px" />
        Copy the secret when you create the key. Most exchanges show it only once.
      </p>
    </section>

    <!-- How the bot trades -->
    <section id="how-it-trades" class="panel scroll-mt-5">
      <header class="px-6 py-4 border-b border-sm-line">
        <h2 class="text-sm font-bold">How the bot trades</h2>
        <p class="mt-1 text-xs text-sm-muted">Two strategies run side by side, each with its own position slots.</p>
      </header>
      <div class="grid md:grid-cols-2">
        <article
          v-for="strategy in strategies"
          :key="strategy.name"
          class="p-6 border-sm-line max-md:border-b md:border-r md:last:border-r-0"
        >
          <div class="flex items-center gap-2">
            <h3 class="text-sm font-bold">{{ strategy.name }}</h3>
            <span
              class="px-1.5 py-0.5 rounded text-[10px] font-bold"
              :class="strategy.tag === 'Main' ? 'bg-sm-teal/10 text-sm-teal' : 'bg-violet-400/10 text-violet-300'"
            >
              {{ strategy.tag }}
            </span>
          </div>
          <p class="mt-2 text-sm text-sm-muted leading-relaxed">{{ strategy.summary }}</p>
          <ul class="mt-4 space-y-2">
            <li v-for="point in strategy.points" :key="point" class="flex items-start gap-2 text-sm text-gray-300">
              <svg class="w-4 h-4 shrink-0 mt-0.5 text-sm-teal" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true">
                <path d="m5 12 5 5 9-10" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
              {{ point }}
            </li>
          </ul>
        </article>
      </div>
      <div class="border-t border-sm-line px-6 py-5">
        <h3 class="text-xs font-semibold text-sm-muted">Built-in protections</h3>
        <dl class="mt-3 grid sm:grid-cols-2 xl:grid-cols-4 gap-3">
          <div v-for="item in protections" :key="item.title" class="rounded-lg bg-white/[0.025] p-4">
            <dt class="text-sm font-semibold">{{ item.title }}</dt>
            <dd class="mt-1.5 text-xs text-sm-muted leading-relaxed">{{ item.text }}</dd>
          </div>
        </dl>
      </div>
    </section>

    <!-- Questions -->
    <section id="faq" class="panel scroll-mt-5">
      <header class="px-6 py-4 border-b border-sm-line">
        <h2 class="text-sm font-bold">Common questions</h2>
        <div class="mt-3 flex flex-wrap gap-2" role="group" aria-label="Question topics">
          <button
            type="button"
            :aria-pressed="category === 'all'"
            class="rounded-full px-3 py-1.5 text-xs font-semibold transition-colors cursor-pointer"
            :class="category === 'all' ? 'bg-sm-teal/15 text-sm-teal' : 'border border-sm-line text-sm-muted hover:text-white'"
            @click="category = 'all'"
          >
            All <span class="tabular-nums opacity-70">{{ faqs.filter(matches).length }}</span>
          </button>
          <button
            v-for="c in faqCategories"
            :key="c.id"
            type="button"
            :aria-pressed="category === c.id"
            :disabled="!counts[c.id]"
            class="rounded-full px-3 py-1.5 text-xs font-semibold transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-default"
            :class="category === c.id ? 'bg-sm-teal/15 text-sm-teal' : 'border border-sm-line text-sm-muted hover:text-white'"
            @click="category = c.id"
          >
            {{ c.label }} <span class="tabular-nums opacity-70">{{ counts[c.id] }}</span>
          </button>
        </div>
      </header>

      <div v-if="groups.length">
        <div v-for="group in groups" :key="group.id" class="border-b border-sm-line last:border-b-0">
          <h3 class="px-6 pt-5 pb-1 text-[11px] font-semibold uppercase tracking-wider text-sm-muted">{{ group.label }}</h3>
          <div class="divide-y divide-sm-line">
            <details v-for="faq in group.items" :key="faq.question" class="group" :open="words.length > 0">
              <summary class="flex items-center justify-between gap-4 px-6 py-4 text-sm font-semibold cursor-pointer list-none hover:text-sm-teal transition-colors">
                {{ faq.question }}
                <span class="text-sm-teal text-lg leading-none transition-transform group-open:rotate-45" aria-hidden="true">+</span>
              </summary>
              <p class="px-6 pb-5 -mt-1 text-sm text-sm-muted leading-relaxed max-w-3xl">{{ faq.answer }}</p>
            </details>
          </div>
        </div>
      </div>
      <div v-else class="px-6 py-10 text-center" role="status">
        <p class="text-sm font-semibold">No questions match "{{ query }}"</p>
        <button type="button" class="mt-2 text-xs font-bold text-sm-teal hover:underline cursor-pointer" @click="clearFilters">Show all questions</button>
      </div>
    </section>

    <!-- Risk -->
    <section id="risk" class="rounded-xl border border-red-900/40 bg-red-950/20 scroll-mt-5">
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
