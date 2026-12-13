/**
 * Adds a JSON-LD structured-data block to the page's head, in the prerendered HTML too.
 *
 * `<` is written as `<` so that no text inside the data can end the script element early
 * (JSON.parse reads it back the same).
 */
export function useJsonLd(data: Record<string, unknown>) {
  useHead({
    script: [
      {
        type: 'application/ld+json',
        innerHTML: JSON.stringify(data).replace(/</g, '\\u003c'),
      },
    ],
  })
}
