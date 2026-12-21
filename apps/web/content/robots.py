"""What `/robots.txt` disallows on the host the website shares with the apps (issue #430).

None of these is a path of the website, whose pages are `/`, `/faq` and `/apps/<slug>`. A test
(`apps/web/tests/test_robots.py`) walks the URLconf and fails on a top-level prefix that is in none
of the lists below, so a new app cannot be forgotten.
"""

#: The apps' signed-in areas: disallowed, so crawlers don't spend time on login redirects.
DISALLOWED_PATHS: tuple[str, ...] = (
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
)

#: The apps' public capability links: deliberately NOT disallowed. Their answers send
#: `X-Robots-Tag: noindex, nofollow` (from the page views, and for `/t/` from
#: `NoindexPathsMiddleware`, whose `NOINDEX_PATH_PREFIXES` setting lists the prefixes it covers), and
#: a crawler that is forbidden to fetch a URL never sees that header, so a Disallow could leave the
#: bare URL indexed when something links to it. `/go/` and `/s/` are redirects to the owner's
#: destination.
CAPABILITY_LINK_PREFIXES: tuple[str, ...] = (
    '/go/',
    '/s/',
    '/t/',
    '/n/',
    '/w/',
    '/q/',
    '/w9s/',
    '/w9r/',
)

#: Other top-level prefixes and files that are neither: the site's own assets and documents.
OTHER_PREFIXES: tuple[str, ...] = (
    '/static/',
    '/media/',
    '/privacy/',
    '/terms/',
    '/sw.js',
    '/manifest.webmanifest',
    '/__e2e__/',
)
