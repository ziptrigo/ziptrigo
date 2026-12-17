#!/bin/sh
# Tests docker/40-site-urls.sh against a tiny fake site root. Run with `npm test`.
set -u

here=$(cd "$(dirname "$0")" && pwd)
script=$here/40-site-urls.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
failures=0

check() { # check <description> <condition exit status>
  if [ "$2" -eq 0 ]; then echo "ok   $1"; else echo "FAIL $1"; failures=$((failures + 1)); fi
}

# fresh: a new site root with the default URL, a lookalike host, and a dotted lookalike.
fresh() {
  root=$work/site
  rm -rf "$root"
  mkdir -p "$root/apps"
  printf '<link rel="canonical" href="https://ziptrigo.com/">\n<a href="https://ziptrigo.com">x</a> https://ziptrigo.com.example https://ziptrigoXcom\n' > "$root/index.html"
  printf '<loc>https://ziptrigo.com/faq</loc>\n<loc>https://ziptrigo.com</loc>\n' > "$root/sitemap.xml"
  printf 'Sitemap: https://ziptrigo.com/sitemap.xml\nhttps://ziptrigo.com.example/x\nHost: https://ziptrigo.com\n' > "$root/robots.txt"
  printf 'https://ziptrigo.com/keep' > "$root/apps/app.js"
}

run() { # run VAR=value ...; sets $status and $err
  err=$work/err
  env -u NUXT_PUBLIC_SITE_URL -u NUXT_PUBLIC_APP_URL SITE_ROOT="$root" "$@" sh "$script" > "$work/out" 2> "$err"
  status=$?
}

has() { grep -qF -- "$2" "$1"; }

# 1. Unset: nothing changes.
fresh; before=$(cat "$root/index.html")
run
check "unset: exit 0" "$status"
[ "$(cat "$root/index.html")" = "$before" ]; check "unset: files untouched" $?

# 2. Staging URL: everything rewritten, lookalikes untouched, no backup files left.
fresh
run NUXT_PUBLIC_SITE_URL=https://staging.ziptrigo.com
check "staging: exit 0" "$status"
has "$root/index.html" 'href="https://staging.ziptrigo.com/"'; check "staging: canonical rewritten" $?
has "$root/index.html" '<a href="https://staging.ziptrigo.com">'; check "staging: bare origin before a quote" $?
has "$root/index.html" 'https://ziptrigo.com.example'; check "staging: longer host untouched" $?
has "$root/index.html" 'https://ziptrigoXcom'; check "staging: dotted lookalike untouched" $?
has "$root/sitemap.xml" '<loc>https://staging.ziptrigo.com/faq</loc>'; check "staging: xml rewritten" $?
has "$root/sitemap.xml" '<loc>https://staging.ziptrigo.com</loc>'; check "staging: origin before a tag" $?
has "$root/robots.txt" 'Sitemap: https://staging.ziptrigo.com/sitemap.xml'; check "staging: txt rewritten" $?
has "$root/robots.txt" 'Host: https://staging.ziptrigo.com'; check "staging: origin at the end of a line" $?
has "$root/robots.txt" 'https://ziptrigo.com.example/x'; check "staging: txt longer host untouched" $?
has "$root/apps/app.js" 'https://ziptrigo.com/keep'; check "staging: scripts untouched" $?
[ -z "$(find "$root" -name '*.bak')" ]; check "staging: no backup files left" $?

# 3. Equal app URL with a trailing slash: no warning.
fresh
run NUXT_PUBLIC_SITE_URL=https://staging.ziptrigo.com NUXT_PUBLIC_APP_URL=https://staging.ziptrigo.com/
check "equal app URL: exit 0" "$status"
[ ! -s "$err" ]; check "equal app URL: no warning" $?
has "$root/index.html" 'href="https://staging.ziptrigo.com/"'; check "equal app URL: site rewritten" $?

# 4. Differing app URL: warning, exit 0, the site is still rewritten.
fresh
run NUXT_PUBLIC_SITE_URL=https://staging.ziptrigo.com NUXT_PUBLIC_APP_URL=https://app-staging.ziptrigo.com
check "differing app URL: exit 0" "$status"
has "$err" 'warning'; check "differing app URL: warning on stderr" $?
has "$root/index.html" 'href="https://staging.ziptrigo.com/"'; check "differing app URL: site rewritten" $?
! grep -rqF app-staging "$root"; check "differing app URL: not written into the pages" $?

# 5. Differing app URL with no site URL: warning, nothing changes, exit 0.
fresh
run NUXT_PUBLIC_APP_URL=https://app.example.com/path
check "app URL alone: exit 0" "$status"

# 6. Invalid site URLs fail.
for bad in ftp://x.example 'https://x.example/path' 'https://x.example;rm'; do
  fresh
  run NUXT_PUBLIC_SITE_URL="$bad"
  [ "$status" -eq 1 ]; check "invalid site URL '$bad': exit 1" $?
done

[ "$failures" -eq 0 ] && echo "all passed" || { echo "$failures failed"; exit 1; }
