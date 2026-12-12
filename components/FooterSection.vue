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
      <div class="mx-auto max-w-6xl px-6 py-5 text-xs">
        <div class="opacity-90">
          ©
          <!-- The page is prerendered: the build's year until the browser shows the current one. -->
          <ClientOnly><span>{{ new Date().getFullYear() }}</span><template #fallback><span>{{ buildYear }}</span></template></ClientOnly>
          ZipTrigo
        </div>
      </div>
    </div>
  </footer>
</template>

<script setup lang="ts">
import { apps } from '~/data/apps'

const { loginUrl, registerUrl, privacyUrl, termsUrl } = useSite()

const buildYear = new Date().getFullYear()
</script>
