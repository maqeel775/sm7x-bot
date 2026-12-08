<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import BrandLogo from '@/components/BrandLogo.vue'
import { riskPoints } from '@/content/risk'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

// ---- which tab is open: "login" or "signup" (kept in the URL as ?mode=signup) ----
const mode = computed(() => (route.query.mode === 'signup' ? 'signup' : 'login'))
const isSignup = computed(() => mode.value === 'signup')

function setMode(next) {
  return router.replace({ path: '/', query: next === 'signup' ? { mode: 'signup' } : {} })
}

// ---- form state ----
const form = reactive({ name: '', email: '', password: '', confirm: '', acceptRisk: false })
const errors = reactive({ name: '', email: '', password: '', confirm: '', acceptRisk: '' })
const notice = reactive({ text: '', ok: false })
const busy = ref(false)
const showPassword = ref(false)
const showConfirm = ref(false)
const showRisk = ref(false)

watch(mode, () => {
  Object.keys(errors).forEach((key) => (errors[key] = ''))
  notice.text = ''
  form.password = ''
  form.confirm = ''
  showConfirm.value = false
  showPassword.value = false
})

// ---- password strength (signup only) ----
const strength = computed(() => {
  const pw = form.password
  if (!pw) return 0
  let score = 0
  if (pw.length >= 8) score++
  if (pw.length >= 12) score++
  if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) score++
  if (/\d/.test(pw) && /[^A-Za-z0-9]/.test(pw)) score++
  return Math.max(1, score)
})
const strengthLabel = computed(() => ['', 'Weak', 'Fair', 'Good', 'Strong'][strength.value])
const strengthColor = computed(
  () => ['', 'bg-red-500', 'bg-amber-400', 'bg-teal-600', 'bg-sm-teal'][strength.value],
)

// ---- validation ----
const emailPattern = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/

function validate() {
  errors.name = isSignup.value && form.name.trim().length < 2 ? 'Enter your name.' : ''
  errors.email = emailPattern.test(form.email.trim()) ? '' : 'Enter a valid email address.'
  if (isSignup.value) {
    errors.password = form.password.length < 8 ? 'Use at least 8 characters.' : ''
    errors.confirm = form.confirm !== form.password ? 'Passwords do not match.' : ''
    errors.acceptRisk = form.acceptRisk ? '' : 'Please accept the Risk Warning to continue.'
  } else {
    errors.password = form.password ? '' : 'Enter your password.'
    errors.confirm = ''
    errors.acceptRisk = ''
  }
  return !Object.values(errors).some(Boolean)
}

function explain(error) {
  if (error.status === 401) return 'Wrong email or password.'
  if (error.status === 409) return 'An account with this email already exists.'
  if (error.status === undefined || error.status >= 502) {
    return 'Cannot reach the server. Is the backend running?'
  }
  return error.message
}

async function submit() {
  notice.text = ''
  if (!validate()) return

  busy.value = true
  const credentials = { email: form.email.trim(), password: form.password }
  let accountCreated = false
  try {
    if (isSignup.value) {
      await auth.register({ name: form.name.trim(), ...credentials })
      accountCreated = true
    }
    // New accounts are logged in straight away.
    await auth.login(credentials)
    router.push({ name: 'dashboard' })
  } catch (error) {
    if (accountCreated) {
      // Rare: the account was saved but the automatic login failed.
      await setMode('login')
      await nextTick()
      notice.text = 'Account created. Log in to continue.'
      notice.ok = true
    } else {
      notice.text = explain(error)
      notice.ok = false
    }
  } finally {
    busy.value = false
  }
}

const inputClass =
  'w-full h-12 bg-sm-black border rounded-lg px-4 text-white text-base sm:text-sm placeholder:text-gray-600 ' +
  'transition focus:outline-hidden focus:border-sm-teal focus:ring-2 focus:ring-sm-teal/20'
const labelClass = 'block text-xs font-semibold text-gray-300 mb-1.5'
const visibilityClass = 'absolute inset-y-0 right-1 min-w-12 rounded-md px-2 text-xs font-semibold text-sm-teal cursor-pointer'
const fieldBorder = (name) => (errors[name] ? 'border-red-500' : 'border-gray-800')

const steps = [
  { title: 'Create your account', text: 'Name, email and password. Under a minute.' },
  { title: 'Connect your exchange', text: 'Paste a trade-only API key and secret from your own exchange.' },
  { title: 'Initialize the bot', text: 'It places and manages trades with hardcoded risk limits.' },
]
</script>

<template>
  <div class="min-h-screen grid lg:grid-cols-2 bg-sm-black text-white font-sans selection:bg-sm-teal selection:text-black">
    <!-- ===== Left: brand panel (desktop only) ===== -->
    <aside class="brand-panel relative hidden lg:flex flex-col justify-between p-12 xl:p-16 overflow-hidden">
      <div class="relative z-10">
        <BrandLogo />
      </div>

      <div class="relative z-10 max-w-lg">
        <h1 class="text-5xl xl:text-6xl font-black leading-[1.08]">
          Trade with the
          <span class="block text-transparent bg-clip-text bg-linear-to-r from-sm-teal to-teal-600">
            Power of AI.
          </span>
        </h1>
        <p class="mt-6 text-gray-300 text-lg leading-relaxed">
          One account, your own exchange, fully automated. Log in to connect your keys and let the bot
          handle execution and risk.
        </p>

        <ol class="mt-10 border-t border-white/10">
          <li
            v-for="(step, index) in steps"
            :key="step.title"
            class="grid grid-cols-[2.75rem_1fr] gap-4 py-4 border-b border-white/10"
          >
            <span class="text-sm-teal text-xs font-black tracking-widest pt-0.5">0{{ index + 1 }}</span>
            <div>
              <p class="font-bold text-sm">{{ step.title }}</p>
              <p class="text-sm text-gray-400 mt-1 leading-relaxed">{{ step.text }}</p>
            </div>
          </li>
        </ol>
      </div>

      <p class="relative z-10 text-xs text-gray-500">
        Non-custodial. SM7X never needs withdrawal permission on your keys.
      </p>
    </aside>

    <!-- ===== Right: form ===== -->
    <main class="flex flex-col min-h-screen lg:border-l lg:border-sm-gray">
      <header class="border-b border-sm-line px-5 py-4 lg:hidden">
        <BrandLogo />
      </header>

      <div class="flex-1 flex items-center justify-center px-5 py-7 sm:px-6 lg:py-16">
        <div class="w-full max-w-md">
          <h2 class="text-3xl font-black tracking-tight">
            {{ isSignup ? 'Create your account' : 'Welcome back' }}
          </h2>
          <p class="mt-2 text-sm text-gray-400">
            {{ isSignup ? 'Create your account, then connect your exchange and choose your plan.' : 'Log in to reach your bot.' }}
          </p>

          <!-- tabs -->
          <div
            class="relative grid grid-cols-2 mt-5 sm:mt-8 p-1 rounded-xl bg-sm-card border border-gray-800"
            role="tablist"
          >
            <div
              class="absolute top-1 bottom-1 left-1 w-[calc(50%-0.25rem)] rounded-lg bg-sm-teal transition-transform duration-300"
              :class="isSignup ? 'translate-x-full' : 'translate-x-0'"
            ></div>
            <button
              type="button"
              role="tab"
              :aria-selected="!isSignup"
              class="relative z-10 py-3 text-xs font-black uppercase tracking-widest rounded-lg transition-colors cursor-pointer"
              :class="!isSignup ? 'text-black' : 'text-gray-400 hover:text-white'"
              @click="setMode('login')"
            >
              Log In
            </button>
            <button
              type="button"
              role="tab"
              :aria-selected="isSignup"
              class="relative z-10 py-3 text-xs font-black uppercase tracking-widest rounded-lg transition-colors cursor-pointer"
              :class="isSignup ? 'text-black' : 'text-gray-400 hover:text-white'"
              @click="setMode('signup')"
            >
              Create Account
            </button>
          </div>

          <div
            v-if="notice.text"
            role="alert"
            class="mt-6 p-3 rounded-lg text-xs font-bold leading-relaxed"
            :class="
              notice.ok
                ? 'bg-sm-teal/10 text-sm-teal border border-sm-teal/30'
                : 'bg-red-900/30 text-red-200 border border-red-900/60'
            "
          >
            {{ notice.text }}
          </div>

          <form class="mt-5 space-y-4 sm:mt-6 sm:space-y-5" novalidate @submit.prevent="submit">
            <div v-if="isSignup">
              <label for="auth_name" :class="labelClass">Full name</label>
              <input
                id="auth_name"
                v-model="form.name"
                type="text"
                autocomplete="name"
                placeholder="Your name"
                :class="[inputClass, fieldBorder('name')]"
                :aria-invalid="!!errors.name"
              />
              <p v-if="errors.name" class="mt-1.5 text-xs text-red-400">{{ errors.name }}</p>
            </div>

            <div>
              <label for="auth_email" :class="labelClass">Email</label>
              <input
                id="auth_email"
                v-model="form.email"
                type="email"
                autocomplete="email"
                placeholder="you@example.com"
                :class="[inputClass, fieldBorder('email')]"
                :aria-invalid="!!errors.email"
              />
              <p v-if="errors.email" class="mt-1.5 text-xs text-red-400">{{ errors.email }}</p>
            </div>

            <div>
              <label for="auth_password" :class="labelClass">Password</label>
              <div class="relative">
                <input
                  id="auth_password"
                  v-model="form.password"
                  :type="showPassword ? 'text' : 'password'"
                  :autocomplete="isSignup ? 'new-password' : 'current-password'"
                  :placeholder="isSignup ? 'At least 8 characters' : 'Your password'"
                  :class="[inputClass, fieldBorder('password'), 'pr-16']"
                  :aria-invalid="!!errors.password"
                />
                <button
                  type="button"
                  :class="visibilityClass"
                  aria-controls="auth_password"
                  :aria-label="showPassword ? 'Hide password' : 'Show password'"
                  @click="showPassword = !showPassword"
                >
                  {{ showPassword ? 'Hide' : 'Show' }}
                </button>
              </div>
              <div v-if="isSignup" class="mt-2">
                <div class="grid grid-cols-4 gap-1.5" aria-hidden="true">
                  <span
                    v-for="n in 4"
                    :key="n"
                    class="h-1 rounded-full transition-colors"
                    :class="n <= strength ? strengthColor : 'bg-gray-800'"
                  ></span>
                </div>
                <p class="mt-1.5 text-xs text-gray-500 h-4" aria-live="polite">{{ strengthLabel }}</p>
              </div>
              <p v-if="errors.password" class="mt-1.5 text-xs text-red-400">{{ errors.password }}</p>
            </div>

            <template v-if="isSignup">
              <div>
                <label for="auth_confirm" :class="labelClass">Confirm password</label>
                <div class="relative">
                  <input
                    id="auth_confirm"
                    v-model="form.confirm"
                    :type="showConfirm ? 'text' : 'password'"
                    autocomplete="new-password"
                    placeholder="Repeat password"
                    :class="[inputClass, fieldBorder('confirm'), 'pr-16']"
                    :aria-invalid="!!errors.confirm"
                  />
                  <button
                    type="button"
                    :class="visibilityClass"
                    aria-controls="auth_confirm"
                    :aria-label="showConfirm ? 'Hide confirm password' : 'Show confirm password'"
                    @click="showConfirm = !showConfirm"
                  >
                    {{ showConfirm ? 'Hide' : 'Show' }}
                  </button>
                </div>
                <p v-if="errors.confirm" class="mt-1.5 text-xs text-red-400">{{ errors.confirm }}</p>
              </div>

              <div>
                <label class="flex items-start gap-3 text-sm text-gray-300 cursor-pointer leading-snug">
                  <input v-model="form.acceptRisk" type="checkbox" class="mt-0.5 w-4 h-4 accent-sm-teal shrink-0" />
                  <span>
                    I understand trading carries risk and accept the
                    <button
                      type="button"
                      class="text-sm-teal font-bold hover:underline cursor-pointer"
                      :aria-expanded="showRisk"
                      aria-controls="risk_text"
                      @click.prevent="showRisk = !showRisk"
                    >
                      Risk Warning</button
                    >.
                  </span>
                </label>
                <div
                  v-if="showRisk"
                  id="risk_text"
                  class="mt-3 p-4 rounded-lg bg-red-900/10 border border-red-900/30 text-xs text-gray-400 space-y-3 leading-relaxed"
                >
                  <p v-for="point in riskPoints" :key="point.title">
                    <strong class="text-white">{{ point.title }}</strong> {{ point.text }}
                  </p>
                </div>
                <p v-if="errors.acceptRisk" class="mt-1.5 text-xs text-red-400">{{ errors.acceptRisk }}</p>
              </div>
            </template>

            <button
              type="submit"
              :disabled="busy"
              class="w-full h-14 bg-sm-teal hover:bg-teal-300 text-black font-black uppercase tracking-widest rounded-lg transition text-sm cursor-pointer disabled:opacity-60 disabled:cursor-progress"
            >
              <template v-if="busy">{{ isSignup ? 'Creating account' : 'Logging in' }}</template>
              <template v-else>{{ isSignup ? 'Create Account' : 'Log In' }}</template>
            </button>
          </form>

          <p class="mt-6 text-center text-sm text-gray-400">
            <template v-if="isSignup">
              Already registered?
              <button type="button" class="text-sm-teal font-bold hover:underline cursor-pointer" @click="setMode('login')">
                Log in
              </button>
            </template>
            <template v-else>
              New to SM7X?
              <button type="button" class="text-sm-teal font-bold hover:underline cursor-pointer" @click="setMode('signup')">
                Create an account
              </button>
            </template>
          </p>
        </div>
      </div>
    </main>
  </div>
</template>

<style scoped>
input:not([type='checkbox']) {
  color-scheme: dark;
}

@media (forced-colors: none) {
  input:is(:autofill, :-webkit-autofill) {
    /* Browsers paint saved credentials with their own background color. */
    box-shadow: inset 0 0 0 100px var(--color-sm-black), var(--tw-ring-shadow, 0 0 transparent);
    -webkit-text-fill-color: white;
    caret-color: white;
    transition: none;
  }
}

.brand-panel {
  background-image:
    linear-gradient(180deg, rgba(5, 5, 5, 0.9) 0%, rgba(5, 5, 5, 0.55) 45%, rgba(5, 5, 5, 0.75) 100%),
    url('@/assets/globe.jpg');
  background-size: cover;
  background-position: bottom center;
}
</style>
