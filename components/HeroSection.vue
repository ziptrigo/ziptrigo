<template>
  <section class="mx-auto max-w-6xl px-6 py-16 sm:py-24">
    <div class="grid items-center gap-12 lg:grid-cols-2">
      <div>
        <div
          class="mb-6 inline-flex items-center gap-2 rounded-full border border-ziptrigo-ink/10 bg-ziptrigo-mist/40 px-4 py-2"
        >
          <Sparkles class="h-4 w-4" aria-hidden="true" />
          <span class="text-xs font-semibold tracking-wide opacity-90">{{ apps.length }} apps · one account</span>
        </div>

        <h1 class="rise-in text-balance text-4xl font-semibold leading-tight tracking-tight sm:text-5xl">
          Everyday online tools. One account. No subscriptions.
        </h1>

        <p class="rise-in rise-in-delay-1 mt-5 max-w-xl text-pretty text-base opacity-85 sm:text-lg">
          Send big files, keep notes and to-dos, track receipts and W-9s, shorten links, make QR codes and
          line up time zones, all in one place.
        </p>

        <p class="rise-in rise-in-delay-1 mt-4 max-w-xl text-pretty text-sm opacity-85 sm:text-base">
          New accounts start with free credits, and much of it costs nothing at all. When something does
          use credits, you see the price first.
        </p>

        <div class="rise-in rise-in-delay-2 mt-8 flex flex-col gap-3 sm:flex-row sm:items-center">
          <a
            :href="registerUrl"
            class="inline-flex items-center justify-center rounded-full bg-ziptrigo-ink px-6 py-3 text-sm font-semibold text-ziptrigo-mist shadow-soft transition hover:bg-ziptrigo-forest focus-ring"
          >
            Create a free account
          </a>
          <NuxtLink
            to="/#apps"
            external
            class="inline-flex items-center justify-center rounded-full border border-ziptrigo-ink/20 px-6 py-3 text-sm font-semibold transition hover:bg-ziptrigo-mist/30 focus-ring"
          >
            See the apps
          </NuxtLink>
        </div>
      </div>

      <div>
        <ul class="card grid grid-cols-2 gap-3 p-5 sm:grid-cols-4" aria-label="ZipTrigo apps">
          <li v-for="app in apps" :key="app.slug">
            <NuxtLink
              :to="`/apps/${app.slug}`"
              class="flex h-full flex-col items-center gap-2 rounded-2xl bg-white/40 p-4 text-center transition hover:bg-white/60 focus-ring"
            >
              <span class="inline-flex h-10 w-10 items-center justify-center rounded-2xl bg-ziptrigo-ink text-ziptrigo-mist">
                <component :is="app.icon" class="h-5 w-5" aria-hidden="true" />
              </span>
              <span class="text-xs font-semibold">{{ app.name }}</span>
            </NuxtLink>
          </li>
        </ul>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { Sparkles } from '@lucide/vue'
import { apps } from '~/data/apps'

const { registerUrl } = useSite()
</script>
