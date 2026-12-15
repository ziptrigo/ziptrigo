<template>
  <div>
    <!--
      A link to the full-size file, so it still opens (in a new tab) without scripts and with a
      modified click (Ctrl/Cmd, Shift, middle button). A plain click opens the lightbox instead.
    -->
    <a
      :href="src"
      target="_blank"
      rel="noopener"
      class="card block overflow-hidden p-2 transition hover:shadow-lg focus-ring"
      @click="onLinkClick"
    >
      <picture>
        <!-- Visitors who ask for reduced motion get the still instead of the animation. -->
        <source v-if="stillSrc" media="(prefers-reduced-motion: reduce)" :srcset="stillSrc" type="image/webp" />
        <img
          :src="src"
          :alt="alt"
          :width="width"
          :height="height"
          loading="lazy"
          decoding="async"
          class="h-auto max-w-full rounded-2xl bg-white"
        />
      </picture>
      <span class="sr-only">(opens a larger view of the picture)</span>
    </a>

    <!-- A native dialog: Esc closes it, focus stays inside and returns to the link, the page behind is inert. -->
    <dialog
      ref="dialog"
      class="lightbox m-auto max-h-none max-w-none overflow-visible bg-transparent p-0"
      :aria-label="alt"
      @click="onDialogClick"
    >
      <div class="relative">
        <!-- Rendered on the first open, so the lightbox costs nothing for a visitor who never opens it. -->
        <picture v-if="opened">
          <source v-if="stillSrc" media="(prefers-reduced-motion: reduce)" :srcset="stillSrc" type="image/webp" />
          <img
            :src="src"
            :alt="alt"
            :width="width"
            :height="height"
            class="block h-auto max-h-[90vh] w-auto max-w-[94vw] rounded-2xl bg-white object-contain shadow-soft"
          />
        </picture>
        <!--
          It overlaps the corner of the picture (white) and the dimmed page (dark), so its ring has
          two parts: a light ring (on-dark) with a dark gap (the shadow), each contrasting with one side.
        -->
        <button
          type="button"
          class="absolute -right-3 -top-3 inline-flex h-10 w-10 items-center justify-center rounded-full bg-ziptrigo-ink text-ziptrigo-mist shadow-soft transition hover:bg-ziptrigo-forest on-dark focus-ring focus-visible:shadow-[0_0_0_2px_var(--color-ziptrigo-ink)]"
          @click="close"
        >
          <X class="h-5 w-5" aria-hidden="true" />
          <span class="sr-only">Close</span>
        </button>
      </div>
    </dialog>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { X } from '@lucide/vue'

/**
 * A picture that opens in a lightbox when clicked. Use it for every picture on the site that
 * deserves a closer look (the logos in the header and footer are not such pictures).
 * `src` is the file shown, an animation if it is one; `stillSrc` is the still that visitors who
 * ask for reduced motion get instead, in the page and in the lightbox.
 */
defineProps<{
  src: string
  alt: string
  width: number
  height: number
  stillSrc?: string
}>()

const dialog = ref<HTMLDialogElement | null>(null)
const opened = ref(false)

function onLinkClick(event: MouseEvent) {
  const el = dialog.value
  if (!el || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
  event.preventDefault()
  opened.value = true
  el.showModal()
}

function close() {
  dialog.value?.close()
}

// The dialog has no padding, so a click that lands on the dialog itself is a click on the backdrop.
function onDialogClick(event: MouseEvent) {
  if (event.target === dialog.value) close()
}
</script>
