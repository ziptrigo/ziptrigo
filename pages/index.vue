<template>
  <main id="main">
    <HeroSection />

    <section id="apps" class="mx-auto max-w-6xl scroll-mt-24 px-6 py-16 sm:py-20" aria-labelledby="apps-title">
      <h2 id="apps-title" class="text-3xl font-semibold tracking-tight">{{ apps.length }} apps, one account</h2>
      <p class="mt-3 max-w-3xl text-base opacity-85">
        Each app does one job well. Use one, or all of them: they share your account, your credits and
        your settings, and some work together, like Receipts telling W-9 Tracker which vendors you paid.
      </p>

      <ul class="mt-10 grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
        <li v-for="app in apps" :key="app.slug">
          <AppCard :app="app" />
        </li>
      </ul>
    </section>

    <section id="how" class="mx-auto max-w-6xl scroll-mt-24 px-6 py-16 sm:py-20" aria-labelledby="how-title">
      <h2 id="how-title" class="text-3xl font-semibold tracking-tight">How it works</h2>
      <p class="mt-3 max-w-3xl text-base opacity-85">
        No plans and no monthly fees. One credit balance works across every app.
      </p>

      <ol class="mt-10 grid gap-6 md:grid-cols-3">
        <li v-for="(step, index) in steps" :key="step.title" class="card p-6">
          <div class="flex items-center gap-3">
            <span
              class="inline-flex h-8 w-8 items-center justify-center rounded-full bg-ziptrigo-ink text-sm font-semibold text-ziptrigo-mist"
              aria-hidden="true"
            >{{ index + 1 }}</span>
            <h3 class="text-lg font-semibold tracking-tight">{{ step.title }}</h3>
          </div>
          <p class="mt-3 text-sm opacity-85">{{ step.text }}</p>
        </li>
      </ol>

      <div class="card mt-6 grid gap-6 p-6 md:grid-cols-2">
        <div>
          <h3 class="text-sm font-semibold">Free, for everyone</h3>
          <ul class="mt-3 space-y-2 text-sm opacity-90">
            <li v-for="item in freeItems" :key="item" class="flex gap-2">
              <Check class="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{{ item }}</span>
            </li>
          </ul>
        </div>
        <div>
          <h3 class="text-sm font-semibold">What uses credits</h3>
          <ul class="mt-3 space-y-2 text-sm opacity-90">
            <li v-for="item in paidItems" :key="item" class="flex gap-2">
              <Coins class="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{{ item }}</span>
            </li>
          </ul>
        </div>
      </div>
    </section>

    <section id="why" class="mx-auto max-w-6xl scroll-mt-24 px-6 py-16 sm:py-20" aria-labelledby="why-title">
      <h2 id="why-title" class="text-3xl font-semibold tracking-tight">Why ZipTrigo</h2>

      <ul class="mt-10 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
        <li v-for="reason in reasons" :key="reason.title" class="card p-6">
          <component :is="reason.icon" class="h-6 w-6" aria-hidden="true" />
          <h3 class="mt-3 text-lg font-semibold tracking-tight">{{ reason.title }}</h3>
          <p class="mt-2 text-sm opacity-85">{{ reason.text }}</p>
        </li>
      </ul>
    </section>

    <FaqSection />

    <section class="mx-auto max-w-6xl px-6 py-16 sm:py-20" aria-label="Get started">
      <CTASection />
    </section>
  </main>
</template>

<script setup lang="ts">
import { Check, Coins, Download, Layers, Mail, ShieldCheck, Terminal, Wallet } from '@lucide/vue'
import { apps } from '~/data/apps'
import { faqPageJsonLd } from '~/data/faq'

usePageSeo({
  description:
    'File transfer, notes, to-dos, receipts, W-9s, short links, QR codes and world time in one account. '
    + 'Free to start, no subscriptions.',
  path: '/',
})

// The same questions and answers as the FAQ section, for search engines.
useJsonLd(faqPageJsonLd())

const steps = [
  {
    title: 'Create a free account',
    text: 'Sign up with your email, or with Google or Microsoft. New accounts start with free credits.',
  },
  {
    title: 'Use any app',
    text: 'Every app is in the same account. Turn off the ones you don\'t need and order the rest your way.',
  },
  {
    title: 'Pay only for what you use',
    text: 'Credits go on things that cost us something, like AI reading or storing files. You always see the price first.',
  },
]

const freeItems = [
  'World Time, and creating, sharing and tracking QR codes',
  'Sending files, and asking others to send files to you',
  'Your first notes, a monthly allowance of tasks and a generous number of short links',
  'Editing, searching, sharing and exporting to CSV in every app',
]

const paidItems = [
  'Reading receipts and W-9s with AI, refunded when a file can\'t be read',
  'Storing files, by size, for as long as you keep them',
  'Extras such as a custom short link alias or detailed statistics, once per link',
  'Downloading every file of an app as zip files',
]

const reasons = [
  {
    icon: Wallet,
    title: 'Pay for use, not for months',
    text: 'No subscriptions, plans or tiers. When credits run out, the things that use them pause and you are told. The free parts keep working.',
  },
  {
    icon: Layers,
    title: 'Tools that work together',
    text: 'One vendor list for Receipts and W-9 Tracker, one notification bell, one balance, one place to sign in.',
  },
  {
    icon: Mail,
    title: 'Email things in',
    text: 'Forward receipts, tasks and W-9s to your own private addresses, and choose which senders are accepted.',
  },
  {
    icon: ShieldCheck,
    title: 'Private by default',
    text: 'Shared links are yours to revoke, location data is removed from images, and only the last 4 digits of a taxpayer ID are kept.',
  },
  {
    icon: Download,
    title: 'Your data, out any time',
    text: 'Export to CSV, XLSX, PDF or zip files. Nothing is locked in.',
  },
  {
    icon: Terminal,
    title: 'An API for every app',
    text: 'A documented API, so you can automate the apps from your own scripts.',
  },
]
</script>
