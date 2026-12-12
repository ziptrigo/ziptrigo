import { watch } from 'vue'

// Restores the saved background-animation choice after hydration and saves every change.
// Done once here, not in the composable, so several callers don't each write localStorage.
export default defineNuxtPlugin((nuxtApp) => {
  const { auroraEnabled } = useAuroraPreference()

  nuxtApp.hook('app:mounted', () => {
    const stored = localStorage.getItem(AURORA_STORAGE_KEY)
    if (stored === '0' || stored === '1') {
      auroraEnabled.value = stored === '1'
    }

    watch(auroraEnabled, (value) => {
      localStorage.setItem(AURORA_STORAGE_KEY, value ? '1' : '0')
    })
  })
})
