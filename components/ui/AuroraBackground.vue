<template>
  <div class="relative flex min-h-dvh flex-col bg-ziptrigo-sage text-ziptrigo-ink antialiased">
    <!--
      Soft blobs painted once (radial gradients, no blur filter) and moved only with `transform`,
      so the browser runs the animation on the compositor: no repaint and no main-thread work per
      frame. Fixed to the viewport so the layers stay small however long the page is. The blob
      styles and keyframes are in assets/css/tailwind.css.
    -->
    <div class="aurora" aria-hidden="true">
      <div class="aurora-blob aurora-blob-forest" />
      <div class="aurora-blob aurora-blob-band" />
      <div class="aurora-blob aurora-blob-moss" />
      <div class="aurora-blob aurora-blob-mist" />
    </div>

    <div class="relative z-10">
      <slot />
    </div>
  </div>
</template>
