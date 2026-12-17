// What robots.txt (server/routes/robots.txt.ts) disallows on the host this site shares with the apps
// (issue #430). None of these is a path of this site, whose pages are /, /faq and /apps/<slug>. Keep
// the lists in step with the apps' URLs: `config/urls.py` in ziptrigo-apps, and the "Adding an app"
// step in its CLAUDE.md that says to update this file when an app is added.

/** The apps' signed-in areas: disallowed, so crawlers don't spend time on login redirects. */
export const disallowedPaths = [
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
]

/**
 * The apps' public capability links: deliberately NOT disallowed. Their answers send
 * `X-Robots-Tag: noindex, nofollow` (from the page views, and for /t/ from ziptrigo-apps'
 * `NoindexPathsMiddleware`, whose `NOINDEX_PATH_PREFIXES` setting lists the prefixes it covers), and a
 * crawler that is forbidden to fetch a URL never sees that header, so a Disallow could leave the bare
 * URL indexed when something links to it. /go/ and /s/ are redirects to the owner's destination.
 * tests/robots.test.mjs fails if one of these is ever disallowed.
 */
export const capabilityLinkPrefixes = ['/go/', '/s/', '/t/', '/n/', '/w/', '/q/', '/w9s/', '/w9r/']
