# ZipTrigo Landing (Nuxt 4 + Tailwind v4)

Marketing site for ZipTrigo: a home page and a page per app (File Transfer, Notes, To-do, Receipts,
Short URLs, QR Codes, World Time, W-9 Tracker). The apps themselves live in the `ziptrigo-apps`
repository. Both share one host, `ziptrigo.com` (staging: `staging.ziptrigo.com`); see "One host" below.

## One host

The host's nginx (in the infra repository) sends this site's own paths to this site's container:
`/faq`, `/apps/...`, `/_nuxt/...`, `/screenshots/...`, `/sitemap.xml`, `/robots.txt`, `/favicon.ico`,
`/icon-32.png`, `/ziptrigo_logo.png`, `/ziptrigo_logo.webp` and `/not-found`; everything else goes to
Django. `/` goes to Django too: a signed-in visitor gets the apps' home, a signed-out one is handed
back to nginx, which serves this site's `index.html`. So the app links here (sign up, sign in, "Open")
are on the same origin, and `robots.txt` disallows the apps' signed-in areas only: their public
links (`/go/`, `/s/`, `/t/`, `/n/`, ...) stay crawlable so crawlers see their `noindex` header
(`data/robots.ts`). A new top-level path on this site
needs the nginx config in the infra repository **and** the guard test
`apps/core/tests/test_website_paths.py` in `ziptrigo-apps` changed together. `app.ziptrigo.com`
forwards to `ziptrigo.com` for a few months, then goes away. `/_website/` is reserved: it is the
internal nginx location Django's `X-Accel-Redirect` hands signed-out visitors on `/` to, and must
never become a page of this site. Links to `/` and `/#...` are real page loads (`external`), so
Django chooses the home page each time, as it does on a reload. The build writes no
`_payload.json` files (`experimental.payloadExtraction` is off), as nginx would not route them here.

## Requirements

- Node.js 24+ (26, the current LTS, is what `.node-version` and the Dockerfile use)

## Local development

```bash
npm install
npm run dev
```

Then open `http://localhost:3000`.

## Build static site (SSG)

This project is configured for static output.

```bash
npm run generate
```

Static files will be generated under `.output/public`.

Absolute URLs in the canonical and Open Graph tags, the sitemap and robots.txt default to
`https://ziptrigo.com`; links to sign up, sign in and open an app default to the same origin, since
the apps share the host. Override for other environments (`NUXT_PUBLIC_APP_URL` defaults to the
site URL, so it is only needed for a build whose apps are elsewhere, such as local development
against another host):

```bash
NUXT_PUBLIC_SITE_URL=https://staging.ziptrigo.com npm run generate
```

## Checks

```bash
npm run typecheck
npm audit
```

## Content

Every app's text (tagline, intro, features, what is free and what uses credits) is in
`data/apps.ts`, which drives the home page cards, the `/apps/<slug>` pages, the footer and the
sitemap. Prices are described in words on purpose: they are settings in the apps, and the
signed-in Costs page there shows the current ones.

Each app page also shows screenshots (`public/screenshots/<slug>/`, WebP, light theme, made-up
sample data), listed per app in the `screenshots` field of `data/apps.ts` with their `width` and
`height`; an app without any just skips that section. When a screenshot is retaken, give the file a
new name (a `-2` suffix or the date) and update its `src` in `data/apps.ts`: nginx caches
`/screenshots/` for a week, so the old name would keep showing the old picture.

The look follows the apps' design system (`ziptrigo-apps`, `docs/ui-design/README.md`): Figtree for
text and IBM Plex Mono for codes, both self-hosted from `assets/fonts` (the site loads nothing from
a font CDN), and the same sage colour scale, set in the `@theme` block of `assets/css/tailwind.css`.

The FAQ page's content is in `data/faq.ts`; the same text is shown on the page and published as
`FAQPage` structured data.

## Docker (static via Nginx)

Build:

```bash
docker build -t ziptrigo-landing .
```

Run (container listens on port 8005):

```bash
docker run --rm -p 8005:8005 ziptrigo-landing
```

Staging and production run the same image. It is built with the production URLs, and a container
that sets `NUXT_PUBLIC_SITE_URL` rewrites it in its pages, sitemap and robots.txt when it starts
(`docker/40-site-urls.sh`). It must be an origin, without a path. The apps' links follow it, as they
are on the same host; a `NUXT_PUBLIC_APP_URL` that differs from it is ignored with a warning (an
older compose file may still set one), never a reason to stop. `npm test` runs the script's test
(`docker/40-site-urls.test.sh`):

```bash
docker run --rm -p 8005:8005 \
  -e NUXT_PUBLIC_SITE_URL=https://staging.ziptrigo.com ziptrigo-landing
```

The deployed containers get theirs from the compose file in the infra repository, and the staging
host's nginx there keeps staging out of search engines.

Open `http://localhost:8005`. The image exposes `/healthz` and declares a `HEALTHCHECK`
against it. Hashed assets under `/_nuxt/` are served with a one-year immutable cache.

## Background animation (Aurora)

This landing page has an animated aurora background, always on (it stops only under
`prefers-reduced-motion: reduce`).

- Wrapper component: `components/ui/AuroraBackground.vue`

### Tuning the effect

The blobs and their keyframes are in the aurora block of `assets/css/tailwind.css`. They animate
only `transform`, so the browser moves already-painted layers on the compositor instead of
repainting every frame; keep it that way (no `filter`, `mix-blend-mode`, `mask-image` or animated
`background-*` on the layer).

1. Animation speed
- `--aurora-duration` on `.aurora` (default `20s`; each blob runs at a multiple of it)

2. Intensity
- `--aurora-intensity` on `.aurora` (opacity multiplier, default `1`)
- the `color-mix(...)` percentages in each `.aurora-blob-*` gradient

3. Palette
- `assets/css/tailwind.css`: the `--color-ziptrigo-*` variables.
- The blob gradients reference these by their full name, e.g. `var(--color-ziptrigo-moss)`.
  The `--color-` prefix is required — dropping it silently breaks the gradient, since an
  unresolvable `var()` makes `background` compute to its initial value.

## Notes

- The logo is served from `public/ziptrigo_logo.webp` (in-page) and
  `public/ziptrigo_logo.png` (Open Graph and Apple touch icon).
- Animations are pure CSS and are disabled under `prefers-reduced-motion: reduce`.
