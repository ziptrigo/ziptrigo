<template>
  <AuroraBackground :enabled="auroraEnabled">
    <a
      href="#main"
      class="sr-only z-[60] rounded-md bg-ziptrigo-ink px-4 py-2 text-sm font-semibold text-ziptrigo-mist focus:not-sr-only focus:fixed focus:left-4 focus:top-4"
    >
      Skip to content
    </a>
    <NavBar />
    <NuxtPage />
    <FooterSection />
  </AuroraBackground>
</template>

<script setup lang="ts">
import AuroraBackground from '~/components/ui/AuroraBackground.vue'

const { auroraEnabled } = useAuroraPreference()
</script>
