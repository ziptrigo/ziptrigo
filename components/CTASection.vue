<template>
  <div class="card on-dark bg-ziptrigo-ink p-8 text-ziptrigo-mist">
    <div class="grid gap-8 lg:grid-cols-2 lg:items-center">
      <div>
        <h2 class="text-3xl font-semibold tracking-tight">{{ title }}</h2>
        <p class="mt-3 max-w-xl text-sm opacity-85">
          Create a free account. New accounts start with free credits, and every app is in the same
          account.
        </p>
      </div>

      <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-end">
        <a
          :href="registerUrl"
          class="inline-flex h-11 items-center justify-center rounded-full bg-ziptrigo-mist px-6 text-sm font-semibold text-ziptrigo-ink transition hover:bg-white focus-ring"
        >
          Create a free account
        </a>
        <a
          :href="loginUrl"
          class="inline-flex h-11 items-center justify-center rounded-full border border-white/20 px-6 text-sm font-semibold text-ziptrigo-mist transition hover:bg-white/10 focus-ring"
        >
          Sign in
        </a>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
withDefaults(defineProps<{ title?: string }>(), { title: 'Start using ZipTrigo today' })

const { registerUrl, loginUrl } = useSite()
</script>
