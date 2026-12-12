/** Key of the saved choice in localStorage: '1' enabled, '0' disabled. */
export const AURORA_STORAGE_KEY = 'ziptrigo:aurora-enabled'

/**
 * Whether the background animation is on. The saved choice is read and kept in localStorage by
 * `plugins/aurora.client.ts`, once per page load, however many components call this.
 */
export function useAuroraPreference() {
  const auroraEnabled = useState<boolean>('aurora-enabled', () => true)

  const toggleAurora = () => {
    auroraEnabled.value = !auroraEnabled.value
  }

  return {
    auroraEnabled,
    toggleAurora,
  }
}
