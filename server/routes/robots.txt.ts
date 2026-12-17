// Prerendered into a static robots.txt, so the Sitemap line names this build's own site.
//
// The apps share this host (issue #430), so what they serve is listed here. None of these is a path
// of this site, whose pages are /, /faq and /apps/<slug>. Keep the list in step with the apps'
// URLs: `config/urls.py` in ziptrigo-apps, and the "Adding an app" step in its CLAUDE.md that says
// to update this file when an app is added.
//
// Only the signed-in areas (and /t/, below) are disallowed. The public capability links (/go/, /s/,
// /n/, /w/, /q/, /w9s/, /w9r/) are deliberately NOT listed: the apps' pages send
// `X-Robots-Tag: noindex, nofollow`, and a crawler that is forbidden to fetch a URL never sees that
// header, so a Disallow could leave the bare URL indexed when something links to it. /go/ and /s/
// are redirects to the owner's destination.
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
  // The file transfer download page does not send `noindex` yet. Move it out of this list once the
  // apps' download page does (ziptrigo-apps follow-up), for the reason above.
  '/t/',
]

export default defineEventHandler((event) => {
  const siteUrl = String(useRuntimeConfig(event).public.siteUrl).replace(/\/$/, '')
  setHeader(event, 'Content-Type', 'text/plain; charset=utf-8')
  const rules = appPaths.map((path) => `Disallow: ${path}`).join('\n')
  return `User-Agent: *\n${rules}\n\nSitemap: ${siteUrl}/sitemap.xml\n`
})
