<template>
  <section id="faq" class="mx-auto max-w-6xl scroll-mt-24 px-6 pt-10 pb-16 sm:pt-14 sm:pb-20" aria-labelledby="faq-title">
    <div class="flex items-center gap-4">
      <span class="inline-flex h-14 w-14 items-center justify-center rounded-2xl bg-ziptrigo-ink text-ziptrigo-mist shadow-soft">
        <CircleQuestionMark class="h-7 w-7" aria-hidden="true" />
      </span>
      <h1 id="faq-title" class="text-4xl font-semibold tracking-tight sm:text-5xl">Questions, answered</h1>
    </div>
    <p class="mt-3 max-w-3xl text-base opacity-85">
      What people ask before they sign up. Anything else? The
      <a :href="privacyUrl" class="rounded-sm font-semibold underline underline-offset-2 focus-ring">Privacy Policy</a>
      and the
      <a :href="termsUrl" class="rounded-sm font-semibold underline underline-offset-2 focus-ring">Terms of Use</a>
      cover the details.
    </p>

    <!-- Native <details>: opens and closes with the keyboard (Enter or Space on the question) and without scripts. -->
    <ul class="mt-10 grid max-w-3xl gap-4">
      <li v-for="item in faqs" :key="item.id">
        <details :id="item.id" class="card group scroll-mt-24">
          <summary
            class="flex cursor-pointer list-none items-center justify-between gap-4 rounded-3xl p-5 text-base font-semibold tracking-tight focus-ring sm:px-6 [&::-webkit-details-marker]:hidden"
          >
            <span>{{ item.question }}</span>
            <ChevronDown
              class="h-5 w-5 shrink-0 transition-transform duration-200 group-open:rotate-180 motion-reduce:transition-none"
              aria-hidden="true"
            />
          </summary>
          <p class="px-5 pb-5 text-sm opacity-90 sm:px-6">
            <template v-for="(part, index) in splitLinks(item.answer)" :key="index">
              <a
                v-if="part.href"
                :href="part.href"
                class="rounded-sm font-semibold underline underline-offset-2 focus-ring"
              >{{ part.text }}</a>
              <template v-else>{{ part.text }}</template>
            </template>
          </p>
        </details>
      </li>
    </ul>
  </section>
</template>

<script setup lang="ts">
import { ChevronDown, CircleQuestionMark } from '@lucide/vue'
import { faqs } from '~/data/faq'

const { privacyUrl, termsUrl } = useSite()

/**
 * A link to an item (`/faq#phone-app`) opens it, on arrival and when the address changes. Without
 * scripts the browser still scrolls to the question, which is then closed.
 */
function openTarget() {
  let id = ''
  try {
    id = decodeURIComponent(location.hash.slice(1))
  } catch {
    return
  }
  const target = id ? document.getElementById(id) : null
  if (target instanceof HTMLDetailsElement && target.closest('#faq')) target.open = true
}

onMounted(() => {
  openTarget()
  window.addEventListener('hashchange', openTarget)
})
onBeforeUnmount(() => window.removeEventListener('hashchange', openTarget))

const URL_PATTERN = /(https?:\/\/[\w.~/-]*[\w~/-])/

/** An answer in pieces, with each web address marked as a link; the text is unchanged. */
function splitLinks(answer: string): { text: string; href?: string }[] {
  return answer
    .split(URL_PATTERN)
    .filter(Boolean)
    .map((text) => (URL_PATTERN.test(text) ? { text, href: text } : { text }))
}
</script>
