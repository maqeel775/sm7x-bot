<script setup>
import { onMounted } from 'vue'
import { storeToRefs } from 'pinia'
import { useSystemStore } from '@/stores/system'

// Developer setup-check page, at /setup.
const system = useSystemStore()
const { checking, backend, database, detail } = storeToRefs(system)

const label = { ok: 'Connected', down: 'Not connected', unknown: 'Not checked' }

onMounted(() => system.check())
</script>

<template>
  <main class="page">
    <RouterLink to="/" class="brand" aria-label="SM7X home">
      <span class="mark" aria-hidden="true"><i v-for="n in 9" :key="n"></i></span>
      <span class="wordmark">SM<b>7X</b></span>
    </RouterLink>

    <section class="card">
      <h1>Project setup check</h1>
      <p class="sub">All three should say Connected before we build the next step.</p>

      <ul class="list">
        <li>
          <span class="dot ok"></span>
          <span class="name">Frontend <small>Vue 3, port 5173</small></span>
          <span class="state ok">Connected</span>
        </li>
        <li>
          <span class="dot" :class="backend"></span>
          <span class="name">Backend <small>Python FastAPI, port 8000</small></span>
          <span class="state" :class="backend">{{ label[backend] }}</span>
        </li>
        <li>
          <span class="dot" :class="database"></span>
          <span class="name">Database <small>PostgreSQL, port 5432</small></span>
          <span class="state" :class="database">{{ label[database] }}</span>
        </li>
      </ul>

      <p v-if="detail" class="detail" role="alert">{{ detail }}</p>

      <button class="btn" type="button" :disabled="checking" @click="system.check()">
        {{ checking ? 'Checking' : 'Check again' }}
      </button>
    </section>
  </main>
</template>

<style scoped>
.page {
  --mint: #2dd4bf;
  --line: #1c2622;
  --muted: #96a39d;
  --dim: #5f6d66;
  --red: #ff6b78;
  --font: 'Montserrat', sans-serif;
  --font-brand: Georgia, serif;
  min-height: 100vh;
  display: grid;
  place-content: center;
  gap: 28px;
  padding: 32px 20px;
  background: radial-gradient(circle at 20% 0%, rgba(45, 212, 191, 0.12), transparent 55%);
}
.brand {
  display: flex;
  align-items: center;
  gap: 12px;
}
.mark {
  display: grid;
  grid-template-columns: repeat(3, 10px);
  gap: 3px;
}
.mark i {
  width: 10px;
  height: 10px;
  border-radius: 1.5px;
  background: var(--mint);
}
.mark i:nth-child(1),
.mark i:nth-child(5),
.mark i:nth-child(7),
.mark i:nth-child(9) {
  background: #fff;
}
.wordmark {
  font-family: var(--font-brand);
  font-size: 28px;
  line-height: 1;
}
.wordmark b {
  color: var(--mint);
  font-weight: 400;
}
.card {
  width: min(520px, 92vw);
  padding: 32px;
  border: 1px solid rgba(45, 212, 191, 0.45);
  border-radius: 22px;
  background: linear-gradient(180deg, rgba(12, 17, 15, 0.94), rgba(7, 10, 9, 0.96));
}
h1 {
  font-size: 24px;
  font-weight: 800;
  letter-spacing: -0.3px;
}
.sub {
  margin-top: 6px;
  font-size: 13.5px;
  color: var(--muted);
}
.list {
  list-style: none;
  margin-top: 22px;
}
.list li {
  display: grid;
  grid-template-columns: 12px 1fr auto;
  align-items: center;
  gap: 14px;
  padding: 16px 0;
  border-top: 1px solid var(--line);
}
.list li:last-child {
  border-bottom: 1px solid var(--line);
}
.name {
  font-weight: 700;
  font-size: 15px;
}
.name small {
  display: block;
  margin-top: 3px;
  font-weight: 500;
  font-size: 12.5px;
  color: var(--muted);
}
.dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--dim);
}
.dot.ok {
  background: var(--mint);
  box-shadow: 0 0 10px rgba(45, 212, 191, 0.7);
}
.dot.down {
  background: var(--red);
}
.state {
  font-size: 12px;
  font-weight: 800;
  letter-spacing: 1px;
  text-transform: uppercase;
  color: var(--muted);
}
.state.ok {
  color: var(--mint);
}
.state.down {
  color: var(--red);
}
.detail {
  margin-top: 16px;
  padding: 12px 14px;
  border: 1px solid rgba(255, 107, 120, 0.4);
  border-radius: 10px;
  background: rgba(255, 107, 120, 0.09);
  color: #ffc2c8;
  font-size: 13px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.btn {
  margin-top: 22px;
  width: 100%;
  height: 52px;
  border: 0;
  border-radius: 10px;
  background: var(--mint);
  color: #04130c;
  font: 900 13px var(--font);
  letter-spacing: 2.2px;
  text-transform: uppercase;
  cursor: pointer;
}
.btn:disabled {
  opacity: 0.65;
  cursor: progress;
}
</style>
