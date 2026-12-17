// Prerendered into a static robots.txt, so the Sitemap line names this build's own site. What it
// disallows, and why the apps' public links are left out, is in data/robots.ts.
import { disallowedPaths } from '../../data/robots'

export default defineEventHandler((event) => {
  const siteUrl = String(useRuntimeConfig(event).public.siteUrl).replace(/\/$/, '')
  setHeader(event, 'Content-Type', 'text/plain; charset=utf-8')
  const rules = disallowedPaths.map((path) => `Disallow: ${path}`).join('\n')
  return `User-Agent: *\n${rules}\n\nSitemap: ${siteUrl}/sitemap.xml\n`
})
