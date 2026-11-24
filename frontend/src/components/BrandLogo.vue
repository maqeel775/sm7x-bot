<template>
  <RouterLink to="/" class="flex items-center gap-2.5" aria-label="SM7X home">
    <img src="@/assets/brand.svg" width="38" height="38" alt="" />
    <div class="flex flex-col">
      <span class="wordmark">SM<span>7</span>X</span>
      <span class="text-[8px] text-gray-400 tracking-[0.2em] mt-1 whitespace-nowrap max-[359px]:hidden">AI INSTITUTIONAL GRADE BOT</span>
    </div>
  </RouterLink>
</template>

<style scoped>
.wordmark {
  font: 600 24px/1 'Fraunces', serif;
  letter-spacing: 1px;
  color: #eaf6f4;
}
.wordmark span { color: #2dd4bf; }
</style>
