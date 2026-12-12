/**
 * Addresses of the site and of the apps, from runtime config (overridable at build time with
 * NUXT_PUBLIC_SITE_URL and NUXT_PUBLIC_APP_URL).
 */
export function useSite() {
  const config = useRuntimeConfig()
  const siteUrl = String(config.public.siteUrl).replace(/\/$/, '')
  const appBase = String(config.public.appUrl).replace(/\/$/, '')

  return {
    siteUrl,
    appUrl: (path = '/') => `${appBase}${path}`,
    registerUrl: `${appBase}/account/register/`,
    loginUrl: `${appBase}/account/login/`,
    privacyUrl: `${appBase}/privacy/`,
    termsUrl: `${appBase}/terms/`,
  }
}
