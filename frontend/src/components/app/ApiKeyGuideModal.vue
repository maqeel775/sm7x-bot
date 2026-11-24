<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

// A short animated guide showing how to create an exchange API key. It opens by
// itself the first time a user visits Exchanges, and from "Watch the guide" after
// that. It names the connected exchange; before one is connected it stays generic.
const props = defineProps({ exchange: { type: String, default: null } })
const emit = defineEmits(['close'])

const VENUES = {
  Bybit: { site: 'bybit.com', demo: 'Demo Trading' },
  BingX: { site: 'bingx.com', demo: 'VST demo' },
  WEEX: { site: 'weex.com', demo: 'Demo trading', passphrase: true },
}
const venue = computed(() => VENUES[props.exchange] || null)
const name = computed(() => (venue.value ? props.exchange : null))
const brand = computed(() => (name.value ? name.value.toUpperCase() : 'EXCHANGE'))
const demo = computed(() => venue.value?.demo || 'Demo account')

const STEP_MS = 5000
const steps = computed(() => [
  {
    label: 'Demo mode',
    title: ['Start in', 'demo trading.'],
    text: name.value
      ? [`Sign in at ${venue.value.site}.`, `Switch to ${demo.value}.`]
      : ['Sign in to your exchange.', 'Switch to its demo account.'],
  },
  {
    label: 'Create key',
    title: ['Create your', 'demo API key.'],
    text: ['Open API management.', 'Create a new key named SM7X Demo.'],
  },
  {
    label: 'Permissions',
    title: ['Allow futures', 'trading.'],
    text: ['Enable futures orders and positions.', 'Keep withdrawals and transfers off.'],
  },
  {
    label: 'Credentials',
    title: ['Save your', 'credentials.'],
    text: venue.value?.passphrase
      ? ['Save the key, secret and passphrase', 'in your password manager.']
      : ['Complete verification. Save the key', 'and secret in your password manager.'],
  },
  {
    label: 'Connect',
    title: ['Connect to', 'SM7X.'],
    text: name.value
      ? [`Exchanges → ${name.value}. Paste your key,`, 'confirm permissions, then connect.']
      : ['Exchanges → choose your exchange. Paste', 'your key, confirm permissions, then connect.'],
  },
  {
    label: 'Verify',
    title: ['Check your', 'connection.'],
    text: ['Look for Connected under Your exchange.'],
  },
])

// ---- playback -------------------------------------------------------------------
const step = ref(0)
const progress = ref(0) // 0..1 within the current step
const playing = ref(true)
const finished = ref(false)
let frame = 0
let last = 0

function tick(now) {
  if (playing.value) {
    progress.value += (now - (last || now)) / STEP_MS
    if (progress.value >= 1) {
      if (step.value < steps.value.length - 1) {
        step.value += 1
        progress.value = 0
      } else {
        progress.value = 1
        playing.value = false
        finished.value = true
      }
    }
  }
  last = now
  frame = requestAnimationFrame(tick)
}

function goTo(index) {
  step.value = index
  progress.value = 0
  finished.value = false
  playing.value = true
}

function togglePlay() {
  if (finished.value) return goTo(0)
  playing.value = !playing.value
}

function barFill(index) {
  if (index < step.value) return 1
  return index === step.value ? progress.value : 0
}

// ---- scale the 960×540 stage to the modal width, like a video -------------------
const frameEl = ref(null)
const scale = ref(0.75)
let observer = null

const closeButton = ref(null)

function onKey(event) {
  if (event.key === 'Escape') emit('close')
}

onMounted(() => {
  document.body.style.overflow = 'hidden'
  window.addEventListener('keydown', onKey)
  closeButton.value?.focus()
  frame = requestAnimationFrame(tick)
  observer = new ResizeObserver(([entry]) => {
    scale.value = entry.contentRect.width / 960
  })
  if (frameEl.value) observer.observe(frameEl.value)
})
onBeforeUnmount(() => {
  document.body.style.overflow = ''
  window.removeEventListener('keydown', onKey)
  cancelAnimationFrame(frame)
  observer?.disconnect()
})
</script>

<template>
  <div
    class="fixed inset-0 z-40 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm"
    @click.self="emit('close')"
  >
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="guide_title"
      class="w-full max-w-3xl max-h-full flex flex-col rounded-xl border border-sm-line bg-sm-panel shadow-2xl"
    >
      <header class="flex items-start justify-between gap-4 px-6 py-4 border-b border-sm-line">
        <div>
          <h2 id="guide_title" class="text-base font-extrabold">
            Connect {{ name ? `${name} ${demo}` : 'your exchange' }} to SM7X
          </h2>
          <p class="mt-1 text-xs text-sm-muted">30-second animated guide · No sound required</p>
        </div>
        <button
          type="button"
          class="shrink-0 h-9 px-3 rounded-lg border border-sm-line text-xs font-semibold text-sm-muted hover:text-white hover:border-[#35423c] cursor-pointer"
          @click="emit('close')"
        >
          Close
        </button>
      </header>

      <div class="p-4 overflow-y-auto">
        <div
          ref="frameEl"
          class="relative w-full overflow-hidden rounded-lg border border-sm-line bg-[#0a1816]"
          :style="{ height: `${540 * scale}px` }"
        >
          <div class="guide-stage" :style="{ transform: `scale(${scale})` }" aria-live="polite">
            <div class="g-top">
              <div class="g-logo">
                <img src="@/assets/brand.svg" alt="" class="w-6 h-6" />
                <span>SM7X</span>
              </div>
              <div class="g-crumb">{{ brand }} DEMO&nbsp;&nbsp;/&nbsp;&nbsp;SETUP GUIDE</div>
            </div>

            <div :key="step" class="g-scene">
              <div class="g-copy">
                <p class="g-count">
                  {{ String(step + 1).padStart(2, '0') }}&nbsp;&nbsp;/&nbsp;&nbsp;06&nbsp;&nbsp;&nbsp;&nbsp;{{ steps[step].label.toUpperCase() }}
                </p>
                <h3 class="g-title">
                  {{ steps[step].title[0] }}<br /><em>{{ steps[step].title[1] }}</em>
                </h3>
                <p class="g-text">
                  <template v-for="(line, i) in steps[step].text" :key="i">{{ line }}<br /></template>
                </p>
              </div>

              <div class="g-card">
                <div class="g-card-head">
                  <b>{{ step >= 4 ? 'SM7X' : brand }}</b>
                  <span>{{ step >= 4 ? 'Dashboard  /  Exchanges' : demo }}</span>
                </div>

                <!-- 1. demo mode -->
                <template v-if="step === 0">
                  <p class="g-card-title">Account menu</p>
                  <div class="g-row">Profile</div>
                  <div class="g-row g-pick" style="--d: 1.2s">{{ demo }}<small>Select</small></div>
                  <div class="g-row">API</div>
                  <span class="g-cursor g-cursor-1" />
                </template>

                <!-- 2. create key -->
                <template v-else-if="step === 1">
                  <p class="g-card-title">Create new key</p>
                  <div class="g-row g-on" style="--d: 0.6s">New API key<small>API</small></div>
                  <div class="g-row g-on" style="--d: 1.4s">Futures trading access</div>
                  <p class="g-label">Key name</p>
                  <div class="g-input"><span class="g-type">SM7X Demo</span></div>
                </template>

                <!-- 3. permissions -->
                <template v-else-if="step === 2">
                  <p class="g-card-title">API permissions</p>
                  <div class="g-row g-on" style="--d: 0.6s">Read<small>On</small></div>
                  <div class="g-row g-on" style="--d: 1.3s">Futures orders &amp; positions<small>On</small></div>
                  <div class="g-row">Withdrawals<small>Off</small></div>
                  <div class="g-row">Transfers<small>Off</small></div>
                </template>

                <!-- 4. credentials -->
                <template v-else-if="step === 3">
                  <p class="g-card-title">Demo credentials</p>
                  <p class="g-label">API key</p>
                  <div class="g-input">DEMO&nbsp;&nbsp;••••&nbsp;&nbsp;••••&nbsp;&nbsp;••••</div>
                  <p class="g-label">API secret</p>
                  <div class="g-input g-focus" style="--d: 1s">••••&nbsp;&nbsp;••••&nbsp;&nbsp;••••&nbsp;&nbsp;••••</div>
                  <template v-if="venue?.passphrase">
                    <p class="g-label">Passphrase</p>
                    <div class="g-input g-focus" style="--d: 2s">••••&nbsp;&nbsp;••••</div>
                  </template>
                  <p class="g-note">Illustrative credentials</p>
                </template>

                <!-- 5. connect -->
                <template v-else-if="step === 4">
                  <p class="g-card-title g-tight">Connect an exchange</p>
                  <p class="g-venue">{{ name || 'Your exchange' }}</p>
                  <p class="g-label">API key</p>
                  <div class="g-input"><span class="g-type">••••••••••••••••</span></div>
                  <p class="g-label">API secret</p>
                  <div class="g-input"><span class="g-type" style="--d: 1.4s">••••••••••••••••</span></div>
                  <p class="g-check"><span>✓</span>Withdrawals and transfers are off</p>
                  <div class="g-button">Connect exchange</div>
                  <span class="g-cursor g-cursor-5" />
                </template>

                <!-- 6. verify -->
                <template v-else>
                  <p class="g-card-title">Your exchange</p>
                  <div class="g-connected">
                    <b>{{ name || 'Your exchange' }}</b>
                    <span>✓ Connected</span>
                  </div>
                </template>
              </div>
            </div>

            <div class="g-steps">
              <button
                v-for="(item, index) in steps"
                :key="item.label"
                type="button"
                class="g-step"
                :class="{ 'g-step-now': index === step }"
                :aria-current="index === step ? 'step' : undefined"
                @click="goTo(index)"
              >
                <span class="g-bar"><span :style="{ transform: `scaleX(${barFill(index)})` }" /></span>
                {{ item.label }}
              </button>
            </div>
          </div>
        </div>

        <div class="mt-3 flex items-center gap-3">
          <button
            type="button"
            class="h-9 px-3 rounded-lg border border-sm-line text-xs font-semibold text-sm-muted hover:text-white hover:border-[#35423c] cursor-pointer"
            @click="togglePlay"
          >
            {{ finished ? 'Replay' : playing ? 'Pause' : 'Play' }}
          </button>
          <p class="text-xs text-sm-muted">Step {{ step + 1 }} of 6 · tap a step to jump to it</p>
        </div>
      </div>

      <footer class="flex flex-col-reverse sm:flex-row sm:items-center sm:justify-between gap-3 px-6 py-4 border-t border-sm-line">
        <RouterLink :to="{ name: 'help' }" class="text-xs font-bold text-sm-teal hover:underline" @click="emit('close')">
          Read the steps instead
        </RouterLink>
        <button
          ref="closeButton"
          type="button"
          class="h-11 px-6 rounded-lg bg-sm-teal hover:bg-teal-300 text-black text-sm font-extrabold transition-colors cursor-pointer"
          @click="emit('close')"
        >
          {{ name ? 'Got it' : 'Got it, connect my exchange' }}
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.guide-stage {
  position: absolute;
  top: 0;
  left: 0;
  display: flex;
  flex-direction: column;
  width: 960px;
  height: 540px;
  padding: 28px 46px 26px;
  transform-origin: 0 0;
  color: #f2f5f1;
  background: #0a1816;
  font-family: Arial, Helvetica, sans-serif;
}
.g-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 18px;
  border-bottom: 1px solid #22332e;
}
.g-logo { display: flex; align-items: center; gap: 10px; font: 26px Georgia, serif; }
.g-crumb, .g-count, .g-card-head span, .g-note, .g-input {
  font-family: 'JetBrains Mono', 'Courier New', monospace;
}
.g-crumb { font-size: 11px; letter-spacing: 1.5px; color: #8fb3a8; }
.g-scene {
  display: grid;
  grid-template-columns: 1fr 434px;
  gap: 40px;
  flex: 1;
  padding-top: 30px;
}
.g-copy { animation: rise 0.6s ease-out both; }
.g-count { font-size: 11px; letter-spacing: 1px; color: #7fd8bb; }
.g-title { margin-top: 26px; font: 42px/1.2 Georgia, serif; color: #f4f6f1; }
.g-title em { color: #86e3c5; }
.g-text { margin-top: 40px; font-size: 15px; line-height: 1.6; color: #e3ebe6; }

.g-card {
  position: relative;
  height: 330px;
  padding: 16px 30px 0;
  overflow: hidden;
  border-radius: 16px;
  background: #f5f4eb;
  color: #142822;
  animation: rise 0.6s 0.15s ease-out both;
}
.g-card-head {
  display: flex;
  gap: 0;
  align-items: baseline;
  padding-bottom: 12px;
  border-bottom: 1px solid #dcdbd0;
}
.g-card-head b { width: 156px; font-size: 15px; letter-spacing: 0.3px; }
.g-card-head span { font-size: 11px; color: #6b766f; white-space: pre; }
.g-card-title { margin: 14px 0 14px; font: 21px Georgia, serif; }
.g-tight { margin-bottom: 4px; }
.g-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  height: 36px;
  margin-bottom: 9px;
  padding: 0 12px;
  border: 1px solid #d3d3c6;
  border-radius: 6px;
  background: #fbfaf4;
  font-size: 15px;
  font-weight: 700;
}
.g-row small { font-size: 11px; font-weight: 700; }
.g-on, .g-pick { animation: turn-on 0.35s var(--d, 0s) ease-out both; }
.g-label { margin: 9px 0 4px; font-size: 12px; font-weight: 700; }
.g-input {
  height: 30px;
  padding: 0 10px;
  display: flex;
  align-items: center;
  border: 1px solid #d3d3c6;
  border-radius: 5px;
  background: #fffef9;
  font-size: 11px;
  color: #33463f;
  overflow: hidden;
  white-space: nowrap;
}
.g-focus { animation: focus 0.3s var(--d, 0s) ease-out both; }
.g-type {
  display: inline-block;
  overflow: hidden;
  white-space: nowrap;
  animation: type 1.2s var(--d, 0.5s) steps(16) both;
}
.g-note { margin-top: 14px; font-size: 10px; color: #7b857f; }
.g-venue { margin-bottom: 2px; font-size: 13px; font-weight: 700; color: #0d6a4a; }
.g-check { display: flex; align-items: center; gap: 6px; margin: 10px 0; font-size: 11px; }
.g-check span {
  display: grid;
  place-items: center;
  width: 13px;
  height: 13px;
  border-radius: 3px;
  background: #0d6a4a;
  color: #fff;
  font-size: 9px;
}
.g-button {
  height: 36px;
  padding: 0 14px;
  display: flex;
  align-items: center;
  border-radius: 6px;
  background: #0d6a4a;
  color: #fff;
  font-size: 15px;
  font-weight: 700;
  animation: press 0.3s 3.2s ease-in-out both;
}
.g-connected {
  margin-top: 36px;
  padding: 20px;
  border: 1px solid #a8d6c3;
  border-radius: 8px;
  background: #d9efe5;
  animation: turn-on 0.4s 0.6s ease-out both;
}
.g-connected b { display: block; font-size: 22px; }
.g-connected span { display: block; margin-top: 8px; font-size: 14px; font-weight: 700; color: #0d6a4a; }

.g-cursor {
  position: absolute;
  width: 0;
  height: 0;
  border-left: 7px solid transparent;
  border-right: 7px solid transparent;
  border-bottom: 18px solid #111;
  transform: rotate(-30deg);
  filter: drop-shadow(0 0 1px #fff);
}
.g-cursor-1 { animation: cursor-1 1.2s ease-out both; }
.g-cursor-5 { animation: cursor-5 3s ease-out both; }

.g-steps {
  display: grid;
  grid-template-columns: repeat(6, 1fr);
  gap: 16px;
  padding-top: 20px;
  border-top: 1px solid #22332e;
}
.g-step {
  text-align: left;
  font-size: 12px;
  color: #a9bbb4;
  cursor: pointer;
  background: none;
}
.g-step-now { color: #fff; font-weight: 700; }
.g-step:focus-visible { outline: 2px solid #86e3c5; outline-offset: 4px; }
.g-bar { display: block; height: 3px; margin-bottom: 10px; background: #2b3b36; overflow: hidden; }
.g-bar span { display: block; height: 100%; background: #86e3c5; transform-origin: 0 0; }

@keyframes rise { from { opacity: 0; transform: translateY(10px); } }
@keyframes turn-on {
  from { background: #fbfaf4; border-color: #d3d3c6; }
  to { background: #dcefe5; border-color: #1d6b50; }
}
@keyframes focus { to { border-color: #1d6b50; border-width: 2px; } }
@keyframes type { from { width: 0; } to { width: 100%; } }
@keyframes press { 50% { transform: scale(0.97); } }
@keyframes cursor-1 { from { left: 300px; top: 290px; } to { left: 330px; top: 166px; } }
@keyframes cursor-5 { 0%, 60% { left: 400px; top: 210px; } 100% { left: 290px; top: 284px; } }

@media (prefers-reduced-motion: reduce) {
  .guide-stage *, .guide-stage *::before { animation-duration: 0.01ms !important; animation-delay: 0s !important; }
}
</style>
