import { DEFAULT_APP_CATEGORY, type ZipTrigoApp } from '~/data/apps'

/**
 * schema.org structured data (JSON-LD) built from the site's own data, for search engines.
 * Pages pass the result to `usePageSeo({ jsonLd })`. Every URL is absolute, from `useSite().siteUrl`.
 */

/** The `@id` of the organization, so other nodes can point at it. */
export function organizationId(siteUrl: string) {
  return `${siteUrl}/#organization`
}

/** The home page: the organization behind the site, and the site, published by it. */
export function homeJsonLd(siteUrl: string) {
  return {
    '@context': 'https://schema.org',
    '@graph': [
      {
        '@type': 'Organization',
        '@id': organizationId(siteUrl),
        name: 'ZipTrigo',
        url: `${siteUrl}/`,
        logo: `${siteUrl}/ziptrigo_logo.png`,
      },
      {
        '@type': 'WebSite',
        '@id': `${siteUrl}/#website`,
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
  const screenshots = (app.screenshots ?? []).map((shot) => `${siteUrl}${shot.src}`)

  return {
    '@context': 'https://schema.org',
    '@type': 'SoftwareApplication',
    name: app.name,
    description,
    url: `${siteUrl}/apps/${app.slug}`,
    applicationCategory: app.category ?? DEFAULT_APP_CATEGORY,
    operatingSystem: 'Web',
    offers: { '@type': 'Offer', price: '0', priceCurrency: 'USD' },
    ...(screenshots.length ? { image: screenshots[0], screenshot: screenshots } : {}),
    publisher: { '@id': organizationId(siteUrl) },
  }
}
