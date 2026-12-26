# Web: the website

## Scope

The website (`apps/web`, issue #450; moved from the separate Nuxt site, now the archived `ziptrigo/ziptrigo-web`): the page `/` for a signed-out
visitor, `/faq`, one page per app (`/apps/<slug>`), `/sitemap.xml`, `/robots.txt`, `/favicon.ico`, the 404 and 500 pages and
the header that adapts to a signed-in visitor. Its look follows the apps' design system (the sage page and the sage-tinted
neutrals, Figtree) but it is **its own light-only page** with its own stylesheet (`apps/web/static/web/css/web.css`, built by
`inv web css`) and no apps chrome (no bell, no product menu, no dark mode). The root page's choice between the website and
the apps' home is `core.md` CORE-28.

## Preconditions

- The test server is running at `http://localhost:8765` (`python tests_e2e/ai/serve.py`), `preflight.md` passed, and
  the stylesheet is built (`serve.py` builds it when it is missing; `inv web css` rebuilds it after a template change): without it the pages are unstyled.
- Two states: **Visitor** (signed out) and **Signed in** as `qa.user@example.com` / `QaE2e-Passw0rd!`.
- Desktop width (1280 px) unless a step says phone (390 px).

## Reference data

Eight apps, in this order, each with a page `/apps/<slug>`:

| App | Slug | Opens | "Uses credits" column | Screenshots |
|---|---|---|---|---|
| File Transfer | `file-transfer` | `/transfer/` | yes | 2 |
| Notes | `notes` | `/notes/` | yes | 2 |
| To-do | `todo` | `/todo/` | yes | 2 |
| Receipts | `receipts` | `/receipts/` | yes | 2 |
| Short URLs | `short-urls` | `/links/` | yes | 2 |
| QR Codes | `qr-codes` | `/qr/` | **no** | 2 |
| World Time | `world-time` | `/time/` | **no** | 2 (the first is an animation) |
| W-9 Tracker | `w9-tracker` | `/w9/` | yes | 2 |

## Cases

### WEB-01 Home page, signed out

**Purpose:** the home page shows what ZipTrigo is, the apps, how it works and why, with the two calls to action.
**Preconditions:** Visitor.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/`. | HTTP 200. Tab title `ZipTrigo — Everyday online tools, one account`. A light sage page with a soft animated background that stays behind the text; the Figtree font (not a system font). Header: logo and `ZipTrigo`, the links **Apps**, **How it works**, **Why ZipTrigo**, **FAQ**, **Sign in** and a dark **Get started free** button. |
| 2 | Look at the first screen. | A badge `8 apps · one account`, the heading `Everyday online tools. One account. No subscriptions.` (H1), two paragraphs, **Create a free account** and **See the apps**, and on the right a card with eight app tiles (icon and name each) in the order of the reference table. The text rises into place once (not with reduced motion). |
| 3 | Scroll. | Sections `8 apps, one account` (eight cards, each with the app's icon, name, one-line description and `Learn more`), `How it works` (three numbered steps, then `Free, for everyone` and `What uses credits` lists, each item with a check or a coins icon), `Why ZipTrigo` (six cards with an icon each) and a dark closing card `Start using ZipTrigo today` with **Create a free account** and **Sign in**. No raw template syntax (`{{`, `{%`), no credit amounts written as numbers. |
| 4 | Click **Apps**, **How it works** and **Why ZipTrigo** in the header. | The page scrolls to each section (the heading is not hidden under the sticky header); the address gets `/#apps`, `/#how`, `/#why`. |
| 5 | Click **Get started free**, then go back and click **Sign in**. | `/account/register/` and `/account/login/` (the apps' pages, same host). |
| 6 | Click an app tile and an app card. | `/apps/<slug>` of that app. |
| 7 | Press `Tab` once on a fresh load. | A **Skip to content** link appears top left; `Enter` focuses the main content (`#main`). Every control shows a visible focus ring (on the dark closing card the ring is light). |
| 8 | Turn on reduced motion in the browser and reload. | The background and the rising text are still. |
| 9 | Look at the footer. | The logo and `Everyday online tools in one account, with one credit balance and no subscriptions.`; `Apps` (all eight, two columns); `Account` (Create an account, Sign in, Privacy Policy, Terms of Use, which go to `/account/register/`, `/account/login/`, `/privacy/`, `/terms/`); `© <current year> ZipTrigo`. |

### WEB-02 An app's page

**Purpose:** each app has a page with what it does, screenshots, its cost and the others.
**Preconditions:** Visitor. Run it for **every** app of the reference table (at least World Time and QR Codes).

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/apps/<slug>`. | HTTP 200. Tab title `<App name> · ZipTrigo`. A `← All apps` link, the app's icon and name as H1, a bold tagline, an introduction, **Create a free account** and **Open <App name>**, and on the right a card `Good for` with three items. |
| 2 | Look at `What it does`. | A grid of feature cards (4 to 6), each with a title and a sentence. |
| 3 | Look at `See it in action`. | Two screenshots (three for File Transfer), each in a card with a caption below, centred, none wider than the page; they load when scrolled to (lazy) and keep their space (the page doesn't jump). |
| 4 | Look at `What it costs`. | A `Free` list and, except for **QR Codes** and **World Time**, a `Uses credits` list next to it; on those two the free list takes the full card. The line `Prices are shown before anything is charged...`. No credit amounts as numbers. |
| 5 | Look at `More in the same account`. | Four app cards: the four apps that follow this one in the table, wrapping round (W-9 Tracker shows File Transfer, Notes, To-do, Receipts). |
| 6 | Click **All apps**. | `/#apps` on the home page. Click **Open <App name>**: the app's address from the table (a visitor is sent to the login page with `next`). |
| 7 | On `/apps/world-time` turn on reduced motion and reload. | The first screenshot is the still picture (no animation); without reduced motion it animates. |
| 8 | Open `/apps/nope` and `/apps/notes/` . | The first is the website's 404 (WEB-06); the second is a `301` to `/apps/notes`. |

### WEB-03 The screenshot lightbox

**Purpose:** a click on a screenshot opens it larger without leaving the page.
**Preconditions:** Visitor, on `/apps/notes`.

| # | Action | Expected result |
|---|---|---|
| 1 | Click the first screenshot. | A dark overlay with the picture large, a round **Close** button on its top right corner, the page behind does not scroll. |
| 2 | Press `Escape`. | It closes; the keyboard focus is back on the screenshot's link. |
| 3 | Open it again and click the backdrop (outside the picture); open it again and click **Close**. | Both close it. |
| 4 | Press `Tab` while it is open. | Focus stays inside (on **Close**); the page behind is not reachable. |
| 5 | `Ctrl`/`Cmd`-click a screenshot (or middle-click). | The picture's file opens in a new tab (`/static/web/screenshots/notes/editor.webp`); no lightbox. |
| 6 | On `/apps/world-time` open the animated screenshot, with and without reduced motion. | Animated without reduced motion; the still with it, also inside the lightbox. |

### WEB-04 The FAQ

**Purpose:** the questions open and close, can be linked to, and say what the Privacy Policy says.
**Preconditions:** Visitor.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/faq`. | HTTP 200, title `FAQ · ZipTrigo`, H1 `Questions, answered`, a sentence linking `Privacy Policy` and `Terms of Use` to `/privacy/` and `/terms/`, seven questions, all closed, and the closing card. |
| 2 | Click a question; press `Tab` to another one and `Enter`/`Space`. | Each opens and closes (the chevron turns) with the mouse and the keyboard. |
| 3 | Open `/faq#phone-app`, then change the address to `/faq#free` without reloading. | `Is there a phone app?` is open on arrival; changing the hash opens `Is it really free to start?` too. |
| 4 | Read the open-source answer. | The address `https://github.com/ziptrigo/ziptrigo` is a link. |
| 5 | View the page source. | One `<script type="application/ld+json">` of type `FAQPage` with the same seven questions and answers as the page. |

### WEB-05 Signed in

**Purpose:** a signed-in visitor sees the same pages, with the header and buttons that lead to their apps.
**Preconditions:** Signed in as `qa.user@example.com`.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/`. | The apps' home page (CORE-01), not the website. |
| 2 | Open `/faq`. | The website's page; the header has only the logo, **FAQ** and a dark **Open your apps** button (no Apps / How it works / Why ZipTrigo, no Sign in, no Get started). The closing card says `Every app is in your account.` and has one button, **Open your apps**. The footer's Account list starts with **Open your apps**. |
| 3 | Click **Open your apps**; go back and click the logo. | Both go to `/`, the apps' home. |
| 4 | Open `/apps/todo`. | The breadcrumb reads `← Your apps` (to `/`); there is one button, **Open To-do** (to `/todo/`), and no **Create a free account**. |
| 5 | Sign in as an account that has not accepted the current terms (a fresh one from the register page, before accepting) and open `/faq` and `/apps/notes`. | Both open; `/todo/` sends this account to the accept page. |
| 6 | Switch to acting as another account (ACC-63: the account page's **Act as**) and open `/faq`. | It opens, the header shows **Open your apps**. |
| 7 | Check the response headers of `/faq` and `/apps/notes`. | `Cache-Control` contains `private` and `Vary` contains `Cookie`. |

### WEB-06 404 and 500 pages

**Purpose:** a path that does not exist gets a page in the look of whoever asks.
**Preconditions:** none; then signed in.

| # | Action | Expected result |
|---|---|---|
| 1 | Signed out, open `/no-such-page` and `/apps/nope`. | HTTP 404 each; the website's look: `404`, `This page doesn’t exist`, `Try the home page, or pick an app from the list at the bottom.` and a **Go to the home page** button (to `/`), the header and the footer with the apps. Tab title `Page not found · ZipTrigo`. (**Note:** the test server runs with `DEBUG = True`, so Django shows its technical 404 page instead: this case needs a server with `DEBUG` off; mark it BLOCKED otherwise, it is covered by `apps/web/tests`.) |
| 2 | Signed in, open `/no-such-page` and `/todo/987654/`. | HTTP 404 in the apps' layout (header with the bell and account menu): `This page doesn’t exist`, **Go to your apps**. |
| 3 | View the source of the signed-out 404. | `<meta name="robots" content="noindex">`. |

### WEB-07 Search engines: sitemap, robots.txt, favicon, structured data

**Purpose:** the files crawlers read are right and use the site's own address.
**Preconditions:** none.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/sitemap.xml`. | XML (`application/xml`); `<loc>` entries for `/`, `/faq` and the eight `/apps/<slug>` pages, each starting with the server's `BASE_URL` (`http://localhost:8765`); `Cache-Control: public, max-age=3600`. |
| 2 | Open `/robots.txt`. | Plain text starting `User-Agent: *`, then `Disallow:` lines for `/account/`, `/api/`, `/admin/`, `/auth/`, `/billing/`, `/notifications/`, `/push/`, `/feedback/`, `/qr/`, `/transfer/`, `/receipts/`, `/vendors/`, `/links/`, `/todo/`, `/notes/`, `/time/`, `/w9/`, and `Sitemap: <BASE_URL>/sitemap.xml`. **No** `Disallow` for `/t/`, `/s/`, `/go/`, `/n/`, `/w/`, `/q/`, `/w9s/`, `/w9r/`, `/faq` or `/apps/`. |
| 3 | Open `/favicon.ico`. | An icon (`image/x-icon`), `Cache-Control: public, max-age=86400`. |
| 4 | View the source of `/` and of `/apps/w9-tracker`. | A `canonical` link, `og:` and `twitter:` tags with the page's own address and an image `<BASE_URL>/static/web/images/ziptrigo_logo.png`; one JSON-LD block (`Organization` + `WebSite` on the home page, `SoftwareApplication` with a free `Offer`, the screenshots as absolute addresses and `FinanceApplication` on W-9 Tracker's). |
| 5 | Open `/static/web/screenshots/notes/editor.webp`. | The picture, `Cache-Control: public, max-age=604800` (a week). |
| 6 | Open `/screenshots/notes/editor.webp`, `/ziptrigo_logo.png`, `/_nuxt/x.js` and `/not-found`. | 404 (the old static site's paths do not exist any more; no redirect, by decision). |

### WEB-08 Phone layout

**Purpose:** the website is usable at 390 px.
**Preconditions:** Visitor, 390 px wide.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/`. | No sideways scroll. The header shows the logo, **Get started** (without `free`) and a menu button; the other links are hidden. The app tiles are two per row, the app cards one per row. |
| 2 | Press the menu button (accessible name `Open menu`). | A panel opens under the header with Apps, How it works, Why ZipTrigo, FAQ and Sign in; the button now says `Close menu` and has `aria-expanded="true"`; pressing it again closes the panel. Following a link closes it. |
| 3 | Open `/apps/notes` and `/faq`. | Content stacks in one column, screenshots shrink to fit, the closing card's buttons stack; no sideways scroll. |
| 4 | Turn JavaScript off and reload `/apps/notes` and `/faq`. | The pages are complete; the menu button does nothing and the menu stays closed; a screenshot opens its file in a new tab; FAQ answers open with their question. |

### WEB-09 Console and requests

**Purpose:** nothing is broken in the background.
**Preconditions:** Visitor; the browser's developer console and network tab open.

| # | Action | Expected result |
|---|---|---|
| 1 | Load `/`, `/faq`, `/apps/notes`. | No console errors. The only requests outside the site are Font Awesome (`cdnjs.cloudflare.com`) and Alpine.js (`cdn.jsdelivr.net`); **no** Tailwind CDN, htmx or Google Fonts. The text font loads from `/static/core/fonts/figtree-latin.woff2` (cached for a year); IBM Plex Mono is not downloaded. |
