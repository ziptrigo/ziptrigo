<template>
  <footer class="mt-16 border-t border-ziptrigo-ink/10">
    <div class="mx-auto grid max-w-6xl gap-10 px-6 py-12 sm:grid-cols-2 lg:grid-cols-4">
      <div>
        <div class="flex items-center gap-3">
          <img
            src="/ziptrigo_logo.webp"
            alt=""
            width="36"
            height="36"
            class="h-9 w-auto rounded-md bg-ziptrigo-mist/60 p-1"
          />
          <div class="text-sm font-semibold">ZipTrigo</div>
        </div>
        <p class="mt-3 max-w-xs text-sm opacity-85">
          Everyday online tools in one account, with one credit balance and no subscriptions.
        </p>
      </div>

      <nav aria-labelledby="footer-apps" class="lg:col-span-2">
        <h2 id="footer-apps" class="text-xs font-semibold uppercase tracking-wide opacity-75">Apps</h2>
        <ul class="mt-3 grid grid-cols-2 gap-x-6 gap-y-2 text-sm">
          <li v-for="app in apps" :key="app.slug">
            <NuxtLink :to="`/apps/${app.slug}`" class="rounded-sm opacity-85 hover:opacity-100 focus-ring">
              {{ app.name }}
            </NuxtLink>
          </li>
        </ul>
      </nav>

      <nav aria-labelledby="footer-account">
        <h2 id="footer-account" class="text-xs font-semibold uppercase tracking-wide opacity-75">Account</h2>
        <ul class="mt-3 space-y-2 text-sm">
          <li><a :href="registerUrl" class="rounded-sm opacity-85 hover:opacity-100 focus-ring">Create an account</a></li>
          <li><a :href="loginUrl" class="rounded-sm opacity-85 hover:opacity-100 focus-ring">Sign in</a></li>
          <li><a :href="privacyUrl" class="rounded-sm opacity-85 hover:opacity-100 focus-ring">Privacy Policy</a></li>
          <li><a :href="termsUrl" class="rounded-sm opacity-85 hover:opacity-100 focus-ring">Terms of Use</a></li>
        </ul>
      </nav>
    </div>

    <div class="border-t border-ziptrigo-ink/10">
      <div class="mx-auto flex max-w-6xl items-center justify-between gap-3 px-6 py-5 text-xs">
        <div class="opacity-90">
          ©
          <!-- The page is prerendered: the build's year until the browser shows the current one. -->
          <ClientOnly><span>{{ new Date().getFullYear() }}</span><template #fallback><span>{{ buildYear }}</span></template></ClientOnly>
          ZipTrigo
        </div>

        <button
          type="button"
          class="inline-flex shrink-0 items-center gap-2 rounded-md border border-ziptrigo-ink/15 bg-ziptrigo-mist/40 px-2 py-1 leading-none text-ziptrigo-ink/80 shadow-sm transition hover:bg-ziptrigo-mist/60 hover:text-ziptrigo-ink focus-ring"
          :aria-pressed="auroraEnabled"
          @click="toggleAurora"
        >
          <Sun v-if="auroraEnabled" class="h-4 w-4" aria-hidden="true" />
          <SunDim v-else class="h-4 w-4" aria-hidden="true" />
          Background animation
        </button>
      </div>
    </div>
  </footer>
</template>

<script setup lang="ts">
import { Sun, SunDim } from '@lucide/vue'
import { apps } from '~/data/apps'

const { auroraEnabled, toggleAurora } = useAuroraPreference()
const { loginUrl, registerUrl, privacyUrl, termsUrl } = useSite()

const buildYear = new Date().getFullYear()
</script>
