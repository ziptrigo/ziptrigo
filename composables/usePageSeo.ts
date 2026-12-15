export const HOME_TITLE = 'ZipTrigo — Everyday online tools, one account'

/**
 * Title, description, canonical URL and social tags of one page, and its structured data when
 * `jsonLd` is given (see `data/jsonLd.ts`). `title` is the page's own name ("Notes"); the home page
 * passes none and gets HOME_TITLE.
 */
export function usePageSeo(options: {
  title?: string
  description: string
  path: string
  jsonLd?: Record<string, unknown>
}) {
  const { siteUrl } = useSite()
  const url = `${siteUrl}${options.path}`
  const image = `${siteUrl}/ziptrigo_logo.png`
  const title = options.title ? `${options.title} · ZipTrigo` : HOME_TITLE

  useHead({ link: [{ rel: 'canonical', href: url }] })
  useSeoMeta({
    title,
    description: options.description,
    ogTitle: title,
    ogDescription: options.description,
    ogUrl: url,
    ogImage: image,
    twitterTitle: title,
    twitterDescription: options.description,
    twitterImage: image,
  })

  if (options.jsonLd) useJsonLd(options.jsonLd)
}
