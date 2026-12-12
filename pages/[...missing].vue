<template>
  <NotFound />
</template>

<script setup lang="ts">
// Any path no page matches. Prerendered at /not-found, which nginx serves (with a 404 status) for
// every unknown path, so the not-found page works without JavaScript.
</script>
