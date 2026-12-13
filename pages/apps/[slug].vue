<template>
  <main v-if="app" id="main">
    <section class="mx-auto max-w-6xl px-6 pt-10 pb-12 sm:pt-14">
      <nav aria-label="Breadcrumb" class="text-sm">
        <NuxtLink to="/#apps" class="inline-flex items-center gap-1 rounded-sm opacity-80 hover:opacity-100 focus-ring">
          <ArrowLeft class="h-4 w-4" aria-hidden="true" />
          All apps
        </NuxtLink>
      </nav>

      <div class="mt-8 grid items-start gap-10 lg:grid-cols-[1fr_20rem]">
        <div>
          <div class="flex items-center gap-4">
            <span class="inline-flex h-14 w-14 items-center justify-center rounded-2xl bg-ziptrigo-ink text-ziptrigo-mist shadow-soft">
              <component :is="app.icon" class="h-7 w-7" aria-hidden="true" />
            </span>
            <h1 class="text-4xl font-semibold tracking-tight sm:text-5xl">{{ app.name }}</h1>
          </div>
          <p class="mt-5 max-w-2xl text-pretty text-lg font-medium opacity-90">{{ app.tagline }}</p>
          <p class="mt-4 max-w-2xl text-pretty text-base opacity-85">{{ app.intro }}</p>

          <div class="mt-8 flex flex-col gap-3 sm:flex-row">
            <a
              :href="registerUrl"
              class="inline-flex items-center justify-center rounded-full bg-ziptrigo-ink px-6 py-3 text-sm font-semibold text-ziptrigo-mist shadow-soft transition hover:bg-ziptrigo-forest focus-ring"
            >
              Create a free account
            </a>
            <a
              :href="appUrl(app.appPath)"
              class="inline-flex items-center justify-center rounded-full border border-ziptrigo-ink/20 px-6 py-3 text-sm font-semibold transition hover:bg-ziptrigo-mist/30 focus-ring"
            >
              Open {{ app.name }}
            </a>
          </div>
        </div>

        <aside class="card p-6" aria-labelledby="good-for">
          <h2 id="good-for" class="text-sm font-semibold">Good for</h2>
          <ul class="mt-3 space-y-2 text-sm opacity-90">
            <li v-for="useCase in app.useCases" :key="useCase" class="flex gap-2">
              <Check class="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{{ useCase }}</span>
            </li>
          </ul>
        </aside>
      </div>
    </section>

    <section class="mx-auto max-w-6xl px-6 py-12" aria-labelledby="features">
      <h2 id="features" class="text-2xl font-semibold tracking-tight">What it does</h2>
      <ul class="mt-8 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
        <li v-for="feature in app.features" :key="feature.title" class="card p-6">
          <h3 class="text-base font-semibold tracking-tight">{{ feature.title }}</h3>
          <p class="mt-2 text-sm opacity-85">{{ feature.text }}</p>
        </li>
      </ul>
    </section>

    <!-- Below the first screen, so every picture can load lazily. An app without screenshots skips this. -->
    <section v-if="app.screenshots?.length" class="mx-auto max-w-6xl px-6 py-12" aria-labelledby="screenshots">
      <h2 id="screenshots" class="text-2xl font-semibold tracking-tight">See it in action</h2>
      <ul class="mt-8 space-y-12">
        <li v-for="shot in app.screenshots" :key="shot.src">
          <figure class="mx-auto w-fit max-w-full">
            <!-- The link opens the full-size file; for an animation, the animation itself, but only after a click. -->
            <a
              :href="shot.src"
              target="_blank"
              rel="noopener"
              class="card block overflow-hidden p-2 transition hover:shadow-lg focus-ring"
            >
              <picture>
                <!-- Visitors who ask for reduced motion get the still instead of the animation. -->
                <source v-if="shot.stillSrc" media="(prefers-reduced-motion: reduce)" :srcset="shot.stillSrc" type="image/webp" />
                <img
                  :src="shot.src"
                  :alt="shot.alt"
                  :width="shot.width"
                  :height="shot.height"
                  loading="lazy"
                  decoding="async"
                  class="h-auto max-w-full rounded-2xl bg-white"
                />
              </picture>
              <span class="sr-only">(opens the full-size picture in a new tab)</span>
            </a>
            <figcaption v-if="shot.caption" class="mt-3 text-center text-sm opacity-85">{{ shot.caption }}</figcaption>
          </figure>
        </li>
      </ul>
    </section>

    <section class="mx-auto max-w-6xl px-6 py-12" aria-labelledby="cost">
      <h2 id="cost" class="text-2xl font-semibold tracking-tight">What it costs</h2>
      <div class="card mt-8 grid gap-6 p-6" :class="app.paid.length ? 'md:grid-cols-2' : ''">
        <div>
          <h3 class="text-sm font-semibold">Free</h3>
          <ul class="mt-3 space-y-2 text-sm opacity-90">
            <li v-for="item in app.free" :key="item" class="flex gap-2">
              <Check class="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{{ item }}</span>
            </li>
          </ul>
        </div>
        <div v-if="app.paid.length">
          <h3 class="text-sm font-semibold">Uses credits</h3>
          <ul class="mt-3 space-y-2 text-sm opacity-90">
            <li v-for="item in app.paid" :key="item" class="flex gap-2">
              <Coins class="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{{ item }}</span>
            </li>
          </ul>
        </div>
      </div>
      <p class="mt-4 max-w-3xl text-sm opacity-85">
        Prices are shown before anything is charged, and the Costs page in your account lists every one.
      </p>
    </section>

    <section class="mx-auto max-w-6xl px-6 py-12" aria-labelledby="other-apps">
      <h2 id="other-apps" class="text-2xl font-semibold tracking-tight">More in the same account</h2>
      <ul class="mt-8 grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
        <li v-for="other in otherApps" :key="other.slug">
          <AppCard :app="other" />
        </li>
      </ul>
    </section>

    <section class="mx-auto max-w-6xl px-6 py-12" aria-label="Get started">
      <CTASection :title="`Start using ${app.name}`" />
    </section>
  </main>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { ArrowLeft, Check, Coins } from '@lucide/vue'
import { apps, findApp } from '~/data/apps'

const route = useRoute()
const slug = String(route.params.slug)
const app = findApp(slug)

if (!app) {
  throw createError({ statusCode: 404, statusMessage: 'Page not found', fatal: true })
}

const { appUrl, registerUrl } = useSite()

const otherApps = computed(() => {
  // The four apps that follow this one, wrapping round, so every page suggests different ones.
  const index = apps.findIndex((candidate) => candidate.slug === slug)
  return Array.from({ length: Math.min(4, apps.length - 1) }, (_, i) => apps[(index + 1 + i) % apps.length]!)
})

usePageSeo({
  title: app.name,
  description: `${app.tagline} ${app.intro.split('. ')[0]}.`,
  path: `/apps/${app.slug}`,
})
</script>
