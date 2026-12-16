import tailwindcss from '@tailwindcss/vite'

// Canonical origin for absolute URLs in social/canonical tags and the sitemap.
// Override at build time with NUXT_PUBLIC_SITE_URL.
const siteUrl = process.env.NUXT_PUBLIC_SITE_URL ?? 'https://ziptrigo.com'

// Where the apps live: sign-up, sign-in and every "Open" button.
// Override at build time with NUXT_PUBLIC_APP_URL, or on the Docker container, where
// docker/40-site-urls.sh rewrites these two defaults at start (keep its copies of them in step).
const appUrl = process.env.NUXT_PUBLIC_APP_URL ?? 'https://app.ziptrigo.com'

export default defineNuxtConfig({
  compatibilityDate: '2026-12-11',
  devtools: { enabled: false },

  css: ['~/assets/css/tailwind.css'],

  vite: {
    plugins: [tailwindcss()],
  },

  // Static Site Generation (SSG). Every page is reached by a link from the home page, which the
  // crawler follows; the two text files are server routes rendered once, and /not-found is the
  // page nginx serves for unknown paths.
  nitro: {
    preset: 'static',
    prerender: {
      crawlLinks: true,
      failOnError: true,
      routes: ['/', '/sitemap.xml', '/robots.txt', '/not-found'],
    },
  },

  // The not-found page is served by nginx for any unknown path. Shipped without scripts: hydrating
  // it would make Nuxt replace the visitor's URL with /not-found (the path it was rendered at).
  routeRules: {
    '/not-found': { noScripts: true },
  },

  runtimeConfig: {
    public: {
      siteUrl,
      appUrl,
    },
  },

  app: {
    head: {
      htmlAttrs: { lang: 'en' },
      meta: [
        { name: 'viewport', content: 'width=device-width, initial-scale=1' },
        { name: 'theme-color', content: '#8FA89E' },
        { property: 'og:type', content: 'website' },
        { property: 'og:site_name', content: 'ZipTrigo' },
        { name: 'twitter:card', content: 'summary' },
      ],
      link: [
        // The PNG has its own name so browsers that cached the old icon fetch the new one.
        { rel: 'icon', type: 'image/png', href: '/icon-32.png', sizes: '32x32' },
        { rel: 'icon', href: '/favicon.ico', sizes: 'any' },
        { rel: 'apple-touch-icon', href: '/ziptrigo_logo.png' },
      ],
    },
  },
})
