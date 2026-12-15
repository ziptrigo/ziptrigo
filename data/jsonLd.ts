import { DEFAULT_APP_CATEGORY, type ZipTrigoApp } from '~/data/apps'

/**
 * schema.org structured data (JSON-LD) built from the site's own data, for search engines.
 * Pages pass the result to `usePageSeo({ jsonLd })`. Every URL is absolute, from `useSite().siteUrl`.
 * The FAQ's `FAQPage` JSON-LD is built in `data/faq.ts`, next to the FAQ text.
 */

/** The `@id` of the organization, so other nodes can point at it. */
export function organizationId(siteUrl: string) {
  return `${siteUrl}/#organization`
}

/** The `@id` of the website, so other nodes can point at it. */
export function websiteId(siteUrl: string) {
  return `${siteUrl}/#website`
}

/**
 * The organization behind the site. The home page and every app page include this same node
 * (validators read one page at a time), and parsers merge them by `@id`.
 */
export function organization(siteUrl: string) {
  return {
    '@type': 'Organization',
    '@id': organizationId(siteUrl),
    name: 'ZipTrigo',
    url: `${siteUrl}/`,
    logo: `${siteUrl}/ziptrigo_logo.png`,
  }
}

/** The home page: the organization behind the site, and the site, published by it. */
export function homeJsonLd(siteUrl: string) {
  return {
    '@context': 'https://schema.org',
    '@graph': [
      organization(siteUrl),
      {
        '@type': 'WebSite',
        '@id': websiteId(siteUrl),
        name: 'ZipTrigo',
        url: `${siteUrl}/`,
        publisher: { '@id': organizationId(siteUrl) },
      },
    ],
  }
}

/**
 * One app's page as a `SoftwareApplication`. The apps run in the browser, and creating an account
 * and using the free parts costs nothing (credits are only for some things), so the offer is 0.
 */
export function appJsonLd(app: ZipTrigoApp, siteUrl: string, description: string) {
  const shots = app.screenshots ?? []
  const screenshots = shots.map((shot) => `${siteUrl}${shot.src}`)
  // `image` is a picture, so an animated first screenshot gives its still frame.
  const first = shots[0]
  const image = first ? `${siteUrl}${first.stillSrc ?? first.src}` : undefined

  return {
    '@context': 'https://schema.org',
    '@type': 'SoftwareApplication',
    name: app.name,
    description,
    url: `${siteUrl}/apps/${app.slug}`,
    applicationCategory: app.category ?? DEFAULT_APP_CATEGORY,
    operatingSystem: 'Web',
    offers: { '@type': 'Offer', price: '0', priceCurrency: 'USD' },
    ...(image ? { image, screenshot: screenshots } : {}),
    isPartOf: { '@id': websiteId(siteUrl) },
    publisher: organization(siteUrl),
  }
}
