<template>
  <main id="main">
    <FaqSection />

    <section class="mx-auto max-w-6xl px-6 pb-16 sm:pb-20" aria-label="Get started">
      <CTASection />
    </section>
  </main>
</template>

<script setup lang="ts">
import { faqPageJsonLd } from '~/data/faq'

usePageSeo({
  title: 'FAQ',
  description:
    'Answers to what people ask before they sign up for ZipTrigo: costs and credits, your data, '
    + 'privacy and how the apps work together.',
  path: '/faq',
  // The same questions and answers as the page shows, for search engines.
  jsonLd: faqPageJsonLd(),
})
</script>
