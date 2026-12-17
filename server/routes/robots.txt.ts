// Prerendered into a static robots.txt, so the Sitemap line names this build's own site.
// The apps share this host (issue #430), so everything they serve is listed here: the signed-in
// pages, the API and the public capability links (short links, shared notes and so on). None of
// these is a path of this site, whose pages are /, /faq and /apps/<slug>.
const appPaths = [
  '/account/',
  '/api/',
  '/admin/',
  '/auth/',
  '/billing/',
  '/notifications/',
  '/push/',
  '/feedback/',
  '/qr/',
  '/transfer/',
  '/receipts/',
  '/vendors/',
  '/links/',
  '/todo/',
  '/notes/',
  '/time/',
  '/w9/',
  '/go/',
  '/s/',
  '/t/',
  '/n/',
  '/w/',
  '/q/',
  '/w9s/',
  '/w9r/',
]

export default defineEventHandler((event) => {
  const siteUrl = String(useRuntimeConfig(event).public.siteUrl).replace(/\/$/, '')
  setHeader(event, 'Content-Type', 'text/plain; charset=utf-8')
  const rules = appPaths.map((path) => `Disallow: ${path}`).join('\n')
  return `User-Agent: *\n${rules}\n\nSitemap: ${siteUrl}/sitemap.xml\n`
})
