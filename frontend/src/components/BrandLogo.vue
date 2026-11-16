<template>
  <RouterLink to="/" class="flex items-center gap-3" aria-label="SM7X home">
    <div class="grid grid-cols-3 gap-[2px] w-7 h-7" aria-hidden="true">
      <div
        v-for="n in 9"
        :key="n"
        class="rounded-[1px]"
        :class="n % 2 === 1 ? 'bg-sm-teal' : 'bg-white'"
      ></div>
    </div>
    <div class="flex flex-col">
      <span class="text-2xl font-serif font-black tracking-widest leading-none text-white">
        SM<span class="text-sm-teal">7X</span>
      </span>
      <span class="text-[8px] text-gray-400 tracking-[0.2em] mt-1 whitespace-nowrap">AI INSTITUTIONAL GRADE BOT</span>
    </div>
  </RouterLink>
</template>
