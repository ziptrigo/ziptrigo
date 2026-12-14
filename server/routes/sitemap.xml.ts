import { apps } from '~~/data/apps'

// Prerendered into a static sitemap.xml by `nuxt generate` (see nitro.prerender in nuxt.config).
export default defineEventHandler((event) => {
  const siteUrl = String(useRuntimeConfig(event).public.siteUrl).replace(/\/$/, '')
  const paths = ['/', '/faq', ...apps.map((app) => `/apps/${app.slug}`)]
  const urls = paths.map((path) => `  <url><loc>${siteUrl}${path}</loc></url>`).join('\n')

  setHeader(event, 'Content-Type', 'application/xml; charset=utf-8')
  return `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}\n</urlset>\n`
})
