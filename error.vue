<template>
  <AuroraBackground :enabled="auroraEnabled">
    <NavBar />
    <NotFound :status-code="error?.statusCode ?? 500" />
    <FooterSection />
  </AuroraBackground>
</template>

<script setup lang="ts">
import type { NuxtError } from '#app'
import AuroraBackground from '~/components/ui/AuroraBackground.vue'

defineProps<{ error: NuxtError }>()

const { auroraEnabled } = useAuroraPreference()
</script>
