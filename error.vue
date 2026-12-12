<template>
  <AuroraBackground :enabled="auroraEnabled">
    <NavBar />
    <main id="main" class="mx-auto max-w-3xl px-6 py-24 text-center">
      <p class="text-sm font-semibold opacity-75">{{ error?.statusCode ?? 404 }}</p>
      <h1 class="mt-3 text-4xl font-semibold tracking-tight">
        {{ error?.statusCode === 404 ? 'This page doesn’t exist' : 'Something went wrong' }}
      </h1>
      <p class="mt-4 text-base opacity-85">Try the home page, or pick an app from the list at the bottom.</p>
      <div class="mt-8">
        <NuxtLink
          to="/"
          class="inline-flex items-center justify-center rounded-full bg-ziptrigo-ink px-6 py-3 text-sm font-semibold text-ziptrigo-mist shadow-soft transition hover:bg-ziptrigo-forest focus-ring"
        >
          Go to the home page
        </NuxtLink>
      </div>
    </main>
    <FooterSection />
  </AuroraBackground>
</template>

<script setup lang="ts">
import type { NuxtError } from '#app'
import AuroraBackground from '~/components/ui/AuroraBackground.vue'

defineProps<{ error: NuxtError }>()

const { auroraEnabled } = useAuroraPreference()

useSeoMeta({ title: 'Page not found · ZipTrigo', robots: 'noindex' })
</script>
