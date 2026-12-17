# ZipTrigo landing
This repo is the ZipTrigo marketing site: Nuxt 4 + Tailwind CSS v4, static output (SSG), served by
Nginx in Docker. Node 26 (`.node-version`, Dockerfile), nginx 1.30.

## Structure
- `data/apps.ts`: the one source for every app's text, icon (`@lucide/vue`) and path in the app.
  The apps live in the `ziptrigo-apps` repo; when an app is added there, or changes what it does or
  costs, update this file. Describe prices in words, never credit amounts (they are settings).
- `pages/index.vue` (home), `pages/apps/[slug].vue` (one page per app, prerendered by crawling the
  home page's links). Unknown paths: `pages/[...missing].vue`, prerendered at `/not-found` without
  scripts (`routeRules`), which nginx serves with a 404 status; `error.vue` covers other errors.
  Both use `components/NotFound.vue`.
- Screenshots: `public/screenshots/<slug>/*.webp`, listed in each app's optional `screenshots` array
  in `data/apps.ts` (`src`, `alt`, `width` and `height` of the file, `caption`) and shown by
  `pages/apps/[slug].vue` under "See it in action" (lazy, in a `card`; an app without any simply
  has no section). They are real captures of the apps in the light theme with made-up sample data
  (no personal details), about 1280 px wide, kept under about 100 KB. For an animation, `src` is
  an animated WebP and `stillSrc` its still, which `prefers-reduced-motion: reduce` gets instead
  (World Time); the lightbox shows `src` either way, as opening it is an explicit click.
  Pictures open in a lightbox, never a new tab: use `components/LightboxImage.vue` (a native
  `<dialog>`; without scripts or with Ctrl/Cmd-click the link still opens the file in a new tab)
  for every picture that deserves a closer look. The header and footer logos are not such pictures.
  Retake them when an app's look changes, and give a retaken file a new name (a `-2` suffix or the
  date) and update its `src` (and `stillSrc`) in `data/apps.ts`: nginx caches `/screenshots/` for
  a week, so a file with the same name would keep serving the old picture.
- `data/faq.ts`: the FAQ, shown on its own page `pages/faq.vue` (linked from the header, listed in
  the sitemap). The one source for both `components/FaqSection.vue` (native `<details>`, works
  without scripts) and the `FAQPage` JSON-LD that `pages/faq.vue` adds with
  `composables/useJsonLd.ts`. Answers are plain text, and the data ones follow the Privacy Policy
  and Terms in the app. Describe costs in words there too.
- Structured data (JSON-LD): `data/jsonLd.ts` builds it from `data/apps.ts` and the site URL, and
  pages pass it to `usePageSeo({ jsonLd })`, which adds it with `composables/useJsonLd.ts` (escapes
  `<`, so no text can end the script early; the FAQ goes the same way). Home: `Organization` +
  `WebSite` in one `@graph` (`/#organization`, `/#website`). Each app page: a `SoftwareApplication`
  (`operatingSystem: Web`, a free `Offer`, screenshots as absolute URLs, `image` the first one's still
  frame, `applicationCategory` from the app's optional `category`, default `UtilitiesApplication`,
  `isPartOf` the WebSite `@id`, `publisher` the full Organization node inline, as validators read
  one page at a time; the FAQ's JSON-LD is in `data/faq.ts`).
  Check changes with Google's Rich Results test / the schema.org validator.
- `allowScripts` in `package.json` lists the dependency install scripts npm may run (esbuild yes,
  fsevents no); npm skips any other.
- **One host** (issue #430): the apps (`ziptrigo-apps`, Django) and this site share `ziptrigo.com`
  (staging `staging.ziptrigo.com`). The infra nginx gives this site only its own paths (`/faq`,
  `/apps/...`, `/_nuxt/...`, `/screenshots/...`, `/sitemap.xml`, `/robots.txt`, `/favicon.ico`,
  `/icon-32.png`, `/ziptrigo_logo.png|webp`, `/not-found`) and everything else goes to Django. `/`
  goes to Django too, which hands a signed-out visitor back to nginx to serve our `index.html`. **A
  new top-level path on this site needs the infra nginx config and the guard test
  `apps/core/tests/test_website_paths.py` in `ziptrigo-apps` changed together**, and must not
  collide with an app path (`data/robots.ts` lists the signed-in app paths robots.txt
  disallows, and says why the public capability links are not in it; `tests/robots.test.mjs`
  fails if one of them, or a page of this site, is ever disallowed). `/_website/` is reserved:
  the internal nginx location of Django's `X-Accel-Redirect` for `/`, never a page of this site.
  Links to the apps are plain `<a href>` on the same origin (no `target="_blank"`). Links to `/` or
  `/#...` use `external` on `NuxtLink` (a real page load, so Django chooses the home page like on a
  reload; the logo of a signed-in visitor must not stay on the marketing page). The build emits no
  `_payload.json` (`experimental.payloadExtraction: false`): nginx routes only the listed paths
  here, so a payload URL would reach Django. `app.ziptrigo.com` only forwards here for a while.
- `composables/useSite.ts`: the site and app URLs (`NUXT_PUBLIC_SITE_URL`, `NUXT_PUBLIC_APP_URL`,
  which defaults to the site URL). Staging and prod run one image, built with the prod URL:
  `docker/40-site-urls.sh` rewrites it in the `.html`, `.xml` and `.txt` files when a container sets
  `NUXT_PUBLIC_SITE_URL` (the app URL is the same origin, so there is one replacement; a differing
  `NUXT_PUBLIC_APP_URL` is ignored with a warning, never fatal, since an older compose file sets
  one). `npm test` runs `docker/40-site-urls.test.sh` and `node --test tests/`; keep the script portable (busybox and BSD
  sed). So take the URLs from `useSite()` or
  the runtime config, never from `process.env` in code that ends up in a script, and keep the URL
  out of files of any other type.
- `composables/usePageSeo.ts`: title, description, canonical and social tags of a page.
- `server/routes/sitemap.xml.ts`, `robots.txt.ts`: prerendered into static files (robots.txt's
  list is `data/robots.ts`).
- The `card` and `focus-ring` utilities are in `assets/css/tailwind.css`.
- `npm run typecheck` must pass; `npm audit` must be clean (build-time vulnerabilities are pinned
  with `overrides` in `package.json`).

## Design system (same as the apps)
The look follows the app's design system (`ziptrigo-apps`, `docs/ui-design/README.md`), so going
from the site to the app feels like one product. Change a colour or font in the app first, then
here.
- **Fonts**: Figtree for text (`font-sans`, the default on every page) and IBM Plex Mono for codes
  (`font-mono`), self-hosted: the latin-subset woff2 files and their SIL OFL texts are in
  `assets/fonts` (copied from `ziptrigo-apps/apps/core/static/core/fonts`, where its README says
  how to refresh them), declared with `@font-face` and `font-display: swap` in
  `assets/css/tailwind.css`. They sit in `assets/`, not `public/`, so the build hashes them and
  nginx serves them from `/_nuxt/` with the one-year immutable cache. `plugins/fonts.ts` preloads
  Figtree (it needs the hashed URL, hence the import); the mono files load only on a page that
  uses `font-mono`. IBM Plex Mono is bundled for codes but no page uses `font-mono` yet, so the
  browser downloads none of it. Figtree has a metric-matched fallback face (`Figtree Fallback`:
  Arial scaled to Figtree's letter width and vertical metrics, listed after it in `--font-sans`) so
  the swap does not shift the layout; recompute its numbers (the comment in `tailwind.css` says how)
  if the Figtree file changes. Never add Google Fonts or any other CDN: the site makes no
  third-party requests. Use `tabular-nums` where digits line up.
- **Colours**: the `@theme` block has the app's `sage-50` to `sage-900` and sage-tinted `gray-50`
  to `gray-950` (the app overrides Tailwind's `gray` the same way; do not use `slate`, `zinc` or
  `neutral`). The `ziptrigo-*` tokens are the site's names for steps of those scales: `ink` is
  `gray-900`, `sage` (the page) is `sage-300` (the app's brand colour), `mist` is `sage-100`,
  `stone` is `sage-400`, `moss` is `sage-500`, `forest` is `sage-600`. The focus ring is `sage-700`
  (`forest` would be 2.9:1 on the page; see Contrast).
- **Contrast**: text is `ink` (`gray-900`) on `sage-300`, 6.6:1 at full strength. Muted text uses
  `opacity-85` at the lowest (5.0:1 on the page; `opacity-80` is 4.6:1, too close, and
  `opacity-75` is 4.2:1): use nothing below `opacity-85` for text. `text-ziptrigo-mist` on
  `bg-ziptrigo-ink` is 12.3:1 (9.2:1 at `opacity-85`).
  **Focus rings** (WCAG 1.4.11 asks 3:1) use `--focus-ring-color`: `sage-700` by default, 3.7:1 on
  the page but only 1.8:1 on `ink`. Every dark surface (`bg-ziptrigo-ink` holding links or
  buttons) gets the `on-dark` utility, which turns the rings inside it `sage-100` (12.3:1 on ink):
  see `CTASection.vue`. A control that is itself dark but sits on the page (the header's sign-up
  button) needs nothing, as its ring is drawn on the page, 2 px away. The lightbox's close button
  overlaps both the white picture and the dark backdrop, so it adds a 2 px dark gap (a
  box-shadow on focus) between the button and a light ring. Do not write class names with
  brackets in this file: Tailwind scans it and would emit them.

## Tailwind v4 notes
There is **no `tailwind.config.js`**. All theme tokens are declared in the `@theme` block of
`assets/css/tailwind.css` and are exported as CSS variables:

- Colors are namespaced: `--color-sage-*`, `--color-gray-*` and the site's `--color-ziptrigo-sage`,
  `--color-ziptrigo-mist`, `--color-ziptrigo-stone`, `--color-ziptrigo-moss`,
  `--color-ziptrigo-forest`, `--color-ziptrigo-ink`. Tailwind emits only the ones a class uses.
- Fonts: `--font-sans`, `--font-mono`. Shadows: `--shadow-soft`.

When referencing a token in raw CSS or a Tailwind arbitrary value, use the **full** variable name
including the `--color-` prefix. An unresolvable `var()` is invalid at computed-value time, so the
whole declaration falls back to its initial value — for `background-image` that means `none`, and
the effect disappears with no console error.

## Background animation (Aurora)
An animated aurora background implemented as a wrapper component,
`components/ui/AuroraBackground.vue`, used by `app.vue` and `error.vue`. It is always on: there is
no toggle, since it runs on the compositor and costs little (issue #23). Only
`prefers-reduced-motion: reduce` stops it.

### Performance notes
The blobs are radial gradients painted once, and the keyframes change only `transform`, so the
browser runs the animation on the compositor: no repaint, no main-thread work per frame. The layer
is `position: fixed`, so its size doesn't grow with the page. Do not add `filter`,
`mix-blend-mode`, `mask-image` or an animated `background-*` to it: each makes every frame repaint
(the old design did all of these and kept the GPU busy; see issue #23).

### Settings you can tweak
All in the aurora block of `assets/css/tailwind.css`:
1. Animation speed — `--aurora-duration` on `.aurora` (base drift time; each blob runs at a
   multiple of it, e.g. `20s` → `30s` slower).
2. Intensity — `--aurora-intensity` on `.aurora` (opacity multiplier), or the per-blob
   `color-mix(...)` percentages.
3. Palette — the `--color-ziptrigo-*` variables (steps of the app's sage scale); each blob uses one
   or two of them.
4. Shape and path — each `.aurora-blob-*` position/size and its `aurora-drift-*` keyframes.

## Motion and accessibility
Animations are pure CSS (no JS animation library). Every animation must stay disabled under
`prefers-reduced-motion: reduce`:
- The aurora blob animations, the hero `.rise-in` classes and `scroll-behavior: smooth` are
  declared *inside* `@media (prefers-reduced-motion: no-preference)`, so the default state is fully
  visible (blobs still, content never stuck at `opacity: 0` if the animation never applies).

## SEO
Head tags live in `nuxt.config.ts`. Absolute URLs derive from `siteUrl`, overridable at build time
with `NUXT_PUBLIC_SITE_URL`.
