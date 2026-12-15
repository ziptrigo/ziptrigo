// Preload the text font: every page uses it above the fold, so fetching it with the CSS (rather
// than after the CSS is parsed) avoids a late swap from the fallback font. The import gives the
// same hashed URL the @font-face in assets/css/tailwind.css points at. IBM Plex Mono is not
// preloaded: no page shows it until something in it uses `font-mono`. A plugin, rather than
// app.vue, so that error.vue gets the link too.
import figtree from '~/assets/fonts/figtree-latin.woff2'

export default defineNuxtPlugin(() => {
  useHead({
    link: [
      // `crossorigin` is required even for same-origin fonts, or the preload is not reused.
      { rel: 'preload', as: 'font', type: 'font/woff2', href: figtree, crossorigin: 'anonymous' },
    ],
  })
})
