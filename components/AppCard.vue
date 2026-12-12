<template>
  <NuxtLink
    :to="`/apps/${app.slug}`"
    class="card group flex h-full flex-col p-6 transition hover:bg-ziptrigo-mist/60 focus-ring"
  >
    <div class="flex items-center gap-3">
      <span class="inline-flex h-10 w-10 items-center justify-center rounded-2xl bg-ziptrigo-ink text-ziptrigo-mist">
        <component :is="app.icon" class="h-5 w-5" aria-hidden="true" />
      </span>
      <h3 class="text-lg font-semibold tracking-tight">{{ app.name }}</h3>
    </div>
    <p class="mt-3 flex-1 text-sm opacity-85">{{ app.tagline }}</p>
    <span class="mt-4 inline-flex items-center gap-1 text-sm font-semibold">
      Learn more
      <ArrowRight class="h-4 w-4 transition group-hover:translate-x-0.5 motion-reduce:transition-none" aria-hidden="true" />
    </span>
  </NuxtLink>
</template>

<script setup lang="ts">
import { ArrowRight } from '@lucide/vue'
import type { ZipTrigoApp } from '~/data/apps'

defineProps<{ app: ZipTrigoApp }>()
</script>
