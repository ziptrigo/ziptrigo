#!/bin/sh
# Points the built pages at another environment when the container starts, so that staging and
# production run the same image. The build holds the production URL (the default in
# nuxt.config.ts); NUXT_PUBLIC_SITE_URL on the container replaces it. Unset, nothing changes. The
# nginx image runs this from /docker-entrypoint.d before nginx starts, and a failure here stops the
# container.
#
# The apps and this site share one host (issue #430), so there is one URL to replace: the apps'
# links in the build are the site's own origin. NUXT_PUBLIC_APP_URL is therefore accepted only when
# it names that same origin (the compose file may still set it); another value fails here, since the
# build cannot tell the two apart and would rewrite both.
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

[ -z "$site" ] || site=$(origin NUXT_PUBLIC_SITE_URL "$site")
[ -z "$app" ] || app=$(origin NUXT_PUBLIC_APP_URL "$app")

# The origin the pages end up with.
effective=${site:-$default}
if [ -n "$app" ] && [ "$app" != "$effective" ]; then
  fail "NUXT_PUBLIC_APP_URL ('$app') must equal the site's origin ('$effective'): the apps and the site share one host"
fi

if [ "$effective" = "$default" ]; then
  exit 0
fi

# Scripts need no change: they read the URL from the config inlined in each page.
find "$root" -type f \( -name '*.html' -o -name '*.xml' -o -name '*.txt' \) \
  -exec sed -i "s#$default#$effective#g" {} +

# Holds after a restart too. It fails if the default changed in nuxt.config.ts and not here,
# which would otherwise leave the pages silently pointing at production.
grep -qF "$effective" "$root/index.html" || fail "found no $default to replace in the build"
echo "$0: $default -> $effective"
