#!/bin/sh
# Points the built pages at another environment when the container starts, so that staging and
# production run the same image. The build holds the production URLs (the defaults in
# nuxt.config.ts); NUXT_PUBLIC_SITE_URL and NUXT_PUBLIC_APP_URL on the container replace them.
# Unset, nothing changes. The nginx image runs this from /docker-entrypoint.d before nginx starts,
# and a failure here stops the container.
set -eu

root=/usr/share/nginx/html

fail() {
  echo "$0: $1" >&2
  exit 1
}

# replace <variable name> <its value> <URL in the build>
replace() {
  url=${2%/}
  if [ -z "$url" ] || [ "$url" = "$3" ]; then
    return 0
  fi

  # An origin only: it goes into a sed expression and into HTML.
  case $url in
    http://?* | https://?*) ;;
    *) fail "$1 must start with http:// or https://, not '$url'" ;;
  esac
  case ${url#*://} in
    *[!A-Za-z0-9.:-]*) fail "$1 must be an origin, without a path, not '$url'" ;;
  esac

  # Scripts need no change: they read both URLs from the config inlined in each page.
  find "$root" -type f \( -name '*.html' -o -name '*.xml' -o -name '*.txt' \) \
    -exec sed -i "s#$3#$url#g" {} +

  # Holds after a restart too. It fails if the default changed in nuxt.config.ts and not here,
  # which would otherwise leave the pages silently pointing at production.
  grep -qF "$url" "$root/index.html" || fail "$1: found no $3 to replace in the build"
  echo "$0: $3 -> $url"
}

replace NUXT_PUBLIC_SITE_URL "${NUXT_PUBLIC_SITE_URL:-}" https://ziptrigo.com
replace NUXT_PUBLIC_APP_URL "${NUXT_PUBLIC_APP_URL:-}" https://app.ziptrigo.com
