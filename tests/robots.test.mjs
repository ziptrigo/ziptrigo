// robots.txt must never disallow the apps' public capability links (see data/robots.ts for why), nor
// any of this site's own pages. Run with `npm test` (Node's own test runner; Node strips the types).
import assert from 'node:assert/strict'
import { test } from 'node:test'

import { capabilityLinkPrefixes, disallowedPaths } from '../data/robots.ts'

const sitePaths = ['/', '/faq', '/apps/qr-codes', '/_nuxt/x.js', '/screenshots/x.webp', '/sitemap.xml']

const blocks = (path) => disallowedPaths.some((rule) => path.startsWith(rule))

test('no capability link is disallowed', () => {
  for (const prefix of capabilityLinkPrefixes) {
    assert.equal(blocks(`${prefix}abc123`), false, `${prefix} must stay crawlable`)
  }
})

test("none of this site's pages is disallowed", () => {
  for (const path of sitePaths) {
    assert.equal(blocks(path), false, `${path} is a page of this site`)
  }
})

test('every rule is a directory prefix', () => {
  for (const rule of disallowedPaths) {
    assert.match(rule, /^\/[a-z0-9]+\/$/)
  }
})
