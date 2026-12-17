<template>
  <header class="sticky top-0 z-50 border-b border-ziptrigo-ink/10 bg-ziptrigo-sage/80 backdrop-blur">
    <div class="mx-auto flex max-w-6xl items-center justify-between gap-4 px-6 py-4">
      <NuxtLink to="/" external class="flex items-center gap-3 rounded-md focus-ring">
        <img
          src="/ziptrigo_logo.webp"
          alt=""
          width="36"
          height="36"
          class="h-9 w-auto rounded-md bg-ziptrigo-mist/60 p-1"
        />
        <span class="text-sm font-semibold tracking-wide">ZipTrigo</span>
      </NuxtLink>

      <nav class="hidden items-center gap-6 text-sm md:flex" aria-label="Primary">
        <NuxtLink
          v-for="item in links"
          :key="item.to"
          class="rounded-md opacity-85 hover:opacity-100 focus-ring"
          :to="item.to"
          :external="isHome(item.to)"
        >
          {{ item.label }}
        </NuxtLink>
      </nav>

      <div class="flex items-center gap-2">
        <a :href="loginUrl" class="hidden rounded-full px-4 py-2 text-sm font-semibold hover:bg-ziptrigo-mist/40 focus-ring sm:inline-flex">
          Sign in
        </a>
        <a
          :href="registerUrl"
          class="inline-flex items-center rounded-full bg-ziptrigo-ink px-4 py-2 text-sm font-semibold text-ziptrigo-mist shadow-soft transition hover:bg-ziptrigo-forest focus-ring"
        >
          Get started<span class="hidden sm:inline">&nbsp;free</span>
        </a>

        <button
          type="button"
          class="inline-flex items-center rounded-md border border-ziptrigo-ink/15 p-2 transition hover:bg-ziptrigo-mist/40 focus-ring md:hidden"
          :aria-expanded="open"
          aria-controls="mobile-nav"
          @click="open = !open"
        >
          <span class="sr-only">{{ open ? 'Close menu' : 'Open menu' }}</span>
          <X v-if="open" class="h-5 w-5" aria-hidden="true" />
          <Menu v-else class="h-5 w-5" aria-hidden="true" />
        </button>
      </div>
    </div>

    <nav
      v-show="open"
      id="mobile-nav"
      aria-label="Primary"
      class="border-t border-ziptrigo-ink/10 md:hidden"
    >
      <div class="mx-auto flex max-w-6xl flex-col px-6 py-2">
        <NuxtLink
          v-for="item in links"
          :key="item.to"
          class="rounded-md px-2 py-3 text-sm hover:bg-ziptrigo-mist/40 focus-ring"
          :to="item.to"
          @click="open = false"
          :external="isHome(item.to)"
        >
          {{ item.label }}
        </NuxtLink>
        <a :href="loginUrl" class="rounded-md px-2 py-3 text-sm hover:bg-ziptrigo-mist/40 focus-ring">Sign in</a>
      </div>
    </nav>
  </header>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { Menu, X } from '@lucide/vue'

const { loginUrl, registerUrl } = useSite()

const links = [
  { to: '/#apps', label: 'Apps' },
  { to: '/#how', label: 'How it works' },
  { to: '/#why', label: 'Why ZipTrigo' },
  { to: '/faq', label: 'FAQ' },
]

// A link to the home page is a real page load (`external`), never a client-side navigation: `/` is
// answered by Django, which gives a signed-in visitor the apps' home, so clicking the logo must
// behave like a reload. On the home page itself a `/#apps` link only scrolls.
const isHome = (to: string) => to === '/' || to.startsWith('/#')

const open = ref(false)

// Close the mobile menu after a link is followed (also covers the back button).
const route = useRoute()
watch(() => route.fullPath, () => {
  open.value = false
})
</script>
