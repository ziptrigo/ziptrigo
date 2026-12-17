#!/bin/sh
# Points the built pages at another environment when the container starts, so that staging and
# production run the same image. The build holds the production URL (the default in
# nuxt.config.ts); NUXT_PUBLIC_SITE_URL on the container replaces it. Unset, nothing changes. The
# nginx image runs this from /docker-entrypoint.d before nginx starts, and a failure here stops the
# container, so only a NUXT_PUBLIC_SITE_URL that is not an origin fails.
#
# The apps and this site share one host (issue #430), so there is one URL to replace: the apps'
# links in the build are the site's own origin. NUXT_PUBLIC_APP_URL no longer changes anything:
# a compose file may still set it (staging's did, to app-staging.ziptrigo.com), so a value that
# differs from the site's origin only logs a warning and is ignored.
#
# Tested by docker/40-site-urls.test.sh (npm test). Portable to busybox (the nginx alpine image)
# and BSD sed (macOS): no GNU-only options.
set -eu

root=${SITE_ROOT:-/usr/share/nginx/html}
default=https://ziptrigo.com

fail() {
  echo "$0: $1" >&2
  exit 1
}

# origin <variable name> <value>: checks it is an origin and prints it without a trailing slash.
origin() {
  url=${2%/}
  # An origin only: it goes into a sed expression and into HTML.
  case $url in
    http://?* | https://?*) ;;
    *) fail "$1 must start with http:// or https://, not '$url'" ;;
  esac
  case ${url#*://} in
    *[!A-Za-z0-9.:-]*) fail "$1 must be an origin, without a path, not '$url'" ;;
  esac
  printf '%s' "$url"
}

site=${NUXT_PUBLIC_SITE_URL:-}
app=${NUXT_PUBLIC_APP_URL:-}

if [ -n "$site" ]; then
  site=$(origin NUXT_PUBLIC_SITE_URL "$site") || exit 1
fi

# The origin the pages end up with.
effective=${site:-$default}

# Ignored, never fatal: the build's app links are the site's own origin.
if [ -n "$app" ] && [ "${app%/}" != "$effective" ]; then
  echo "$0: warning: ignoring NUXT_PUBLIC_APP_URL ('$app'); the apps share the site's origin ('$effective')" >&2
fi

if [ "$effective" = "$default" ]; then
  exit 0
fi

# The default as a regular expression (its dots are literal), followed by a character that cannot
# continue a host name, so https://ziptrigo.com.example is left alone.
pattern=$(printf '%s' "$default" | sed 's/\./\\./g')

# Scripts need no change: they read the URL from the config inlined in each page.
# -i.bak is the one in-place form GNU, busybox and BSD sed all take; the copies are removed after.
find "$root" -type f \( -name '*.html' -o -name '*.xml' -o -name '*.txt' \) \
  -exec sed -i.bak -E "s#${pattern}([^A-Za-z0-9.-]|\$)#${effective}\\1#g" {} +
find "$root" -type f -name '*.bak' -delete

# Holds after a restart too. It fails if the default changed in nuxt.config.ts and not here,
# which would otherwise leave the pages silently pointing at production.
grep -qF "$effective" "$root/index.html" || fail "found no $default to replace in the build"
echo "$0: $default -> $effective"
