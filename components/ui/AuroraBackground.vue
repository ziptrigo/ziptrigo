<template>
  <div class="relative flex min-h-dvh flex-col bg-ziptrigo-sage text-ziptrigo-ink antialiased">
    <!--
      Soft blobs painted once (radial gradients, no blur filter) and moved only with `transform`,
      so the browser runs the animation on the compositor: no repaint and no main-thread work per
      frame. Fixed to the viewport so the layers stay small however long the page is. The blob
      styles and keyframes are in assets/css/tailwind.css.
    -->
    <div v-if="enabled" class="aurora" aria-hidden="true">
      <div class="aurora-blob aurora-blob-forest" />
      <div class="aurora-blob aurora-blob-band" />
      <div class="aurora-blob aurora-blob-moss" />
      <div class="aurora-blob aurora-blob-mist" />
    </div>

    <div v-else class="pointer-events-none absolute inset-0 overflow-hidden" aria-hidden="true">
      <div
        class="absolute -left-24 -top-24 h-96 w-96 rounded-full bg-ziptrigo-mist/70 blur-3xl"
      />
      <div
        class="absolute right-[-6rem] top-24 h-[28rem] w-[28rem] rounded-full bg-ziptrigo-forest/20 blur-3xl"
      />
      <div
        class="absolute bottom-[-10rem] left-1/3 h-[30rem] w-[30rem] rounded-full bg-ziptrigo-moss/25 blur-3xl"
      />
    </div>

    <div class="relative z-10">
      <slot />
    </div>
  </div>
</template>

<script setup lang="ts">
type Props = {
  enabled?: boolean
}

withDefaults(defineProps<Props>(), {
  enabled: true,
})
</script>
