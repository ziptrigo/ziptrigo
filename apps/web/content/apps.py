"""What the website says about each app: the one source of the home page cards, the app pages, the
footer and the sitemap (moved from `data/apps.ts` of the old Nuxt site, issue #450).

Keep it in step with the apps themselves: a new app, or a change to what one does or costs, is a
change here. Costs are described in words, never credit amounts: prices are settings that can
change, and the signed-in Costs page is the place that always shows the current ones.

The name, the icon and where "Open" goes come from the app's `ProductApp` registration, found by
`label`; a test fails when a registered product has no entry here, or an entry has no product.
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Feature:
    title: str
    text: str


@dataclass(frozen=True, slots=True)
class Screenshot:
    """A real screenshot of the app (light theme, made-up sample data, no personal details).

    Files live in `static/web/screenshots/<slug>/` as WebP; `width` and `height` are the file's own
    size, so the browser reserves the space before it loads. When a screenshot is retaken, give the
    file a new name (a `-2` suffix or the date) and update `src`: the files are cached for a week.
    """

    src: str
    """Path under `static/`, `web/screenshots/<slug>/<name>.webp`."""
    alt: str
    width: int
    height: int
    caption: str = ''
    still_src: str = ''
    """Set when `src` is an animation: a still of the same size, shown instead to visitors who ask
    for reduced motion. The link to the full-size file still opens `src`."""


#: The subset of Google's `applicationCategory` values (of a `SoftwareApplication`) this site uses.
DEFAULT_APP_CATEGORY = 'UtilitiesApplication'


@dataclass(frozen=True, slots=True)
class WebApp:
    label: str
    """The `ProductApp.label` this describes."""
    slug: str
    tagline: str
    """One line, shown on cards and as the page's subtitle."""
    intro: str
    """Two or three sentences for the top of the app's page."""
    features: tuple[Feature, ...]
    use_cases: tuple[str, ...]
    free: tuple[str, ...]
    paid: tuple[str, ...]
    category: str = DEFAULT_APP_CATEGORY
    screenshots: tuple[Screenshot, ...] = ()


APPS: tuple[WebApp, ...] = (
    WebApp(
        label='file_transfer',
        slug='file-transfer',
        tagline='Send large files with a link, and ask others to send files to you.',
        intro='Upload files of any type, share one link, and decide how long it lives, how many times it can be downloaded and whether it needs a password. Need files from someone else? Send them a request link and their uploads land in your account.',
        features=(
            Feature(
                title='Big uploads that resume',
                text='Files go straight to secure storage in parts. If the connection drops, pick up where you left off.',
            ),
            Feature(
                title='Your link, your rules',
                text='Set an expiry date, a download limit or a password. Add or remove files after sending, or delete it all at any time.',
            ),
            Feature(
                title='Previews before downloading',
                text='Recipients can look at images, PDFs and text files before they download them.',
            ),
            Feature(
                title='Request files from others',
                text='Share an upload link with anyone, only signed-in people or specific addresses, with limits on size and count.',
            ),
            Feature(
                title='Photo albums',
                text='Send photos as an album: recipients browse them full screen, pick the ones they want and download them in low or high res. Choose the cover and the order, before or after sending.',
            ),
            Feature(
                title='A log of every download',
                text='See when your files were downloaded, and get a QR code of the link for printed material.',
            ),
        ),
        use_cases=(
            'Send a photo shoot or a video to a client',
            'Collect documents from several people in one place',
            'Hand over files that are too big for email',
        ),
        free=('Sending a transfer', 'Requesting files from others', '"Download all" as a zip'),
        paid=(
            'Keeping files available: a small daily storage charge, by size, while a transfer is active',
        ),
        screenshots=(
            Screenshot(
                src='web/screenshots/file-transfer/send.webp',
                alt='The Send files page with three files uploaded, a title, a recipient and a message, and the expiry, download limit and password fields filled in.',
                width=780,
                height=1230,
                caption='Choose how long the link lives, how many downloads it allows and whether it needs a password.',
            ),
            Screenshot(
                src='web/screenshots/file-transfer/download.webp',
                alt='A download page titled Weekend trip photos, listing four files with Preview and Download buttons and a Download all (.zip) button.',
                width=680,
                height=644,
                caption='What the recipient sees: previews, one-click downloads and a single zip of everything.',
            ),
            Screenshot(
                src='web/screenshots/file-transfer/album.webp',
                alt='A photo album titled A week in the Algarve, with a large cover, 18 photos in a grid, and buttons to select photos and download them all.',
                width=1280,
                height=860,
                caption='A photo album: browse full screen, pick photos and download them in low or high res.',
            ),
        ),
    ),
    WebApp(
        label='notes',
        slug='notes',
        category='BusinessApplication',
        tagline='Markdown notes with tags, history and links you can share.',
        intro='Write in Markdown with a live preview: tables, checklists and code with syntax colouring. Every save is kept in the history, so nothing is lost, and a note can be shared read-only or editable with a link.',
        features=(
            Feature(
                title='Live preview',
                text='See the formatted note as you type, side by side or on its own.',
            ),
            Feature(
                title='Version history',
                text='Look at any earlier version and restore it. Two people editing at once never overwrite each other silently.',
            ),
            Feature(
                title='Share by link',
                text='Read-only or editable links, with an expiry date and a QR code. Revoke them whenever you like.',
            ),
            Feature(
                title='Images in notes',
                text='Paste, drop or upload images. Location and camera data are removed, and big photos are shrunk.',
            ),
            Feature(
                title='Tags, search and saved filters',
                text='Find any note by its words, tags or when it changed, and save the searches you repeat.',
            ),
            Feature(
                title='Archive and Trash',
                text='Keep the list tidy without losing anything; restore from the Trash for 30 days.',
            ),
        ),
        use_cases=(
            'Meeting notes and checklists',
            'A shared shopping list or packing list',
            'Code snippets and how-tos you keep coming back to',
        ),
        free=(
            'Your first notes, for as long as they live',
            'Tags, history, sharing, search and saved filters',
        ),
        paid=('Notes beyond the free ones, with a yearly renewal', 'Storing images, by size'),
        screenshots=(
            Screenshot(
                src='web/screenshots/notes/editor.webp',
                alt='The note editor with the Markdown text on the left and the formatted preview on the right: a heading, a numbered list, a table and a checklist.',
                width=1280,
                height=1062,
                caption='Write in Markdown and see the result as you type.',
            ),
            Screenshot(
                src='web/screenshots/notes/note.webp',
                alt='A saved note with a tag, buttons for Share, History, Duplicate, Download, Copy and Archive, and the formatted meeting notes below.',
                width=1280,
                height=968,
                caption='Sharing, history, tags and the archive are one click away.',
            ),
        ),
    ),
    WebApp(
        label='todo',
        slug='todo',
        category='BusinessApplication',
        tagline='Tasks with due dates, repeats, reminders and projects.',
        intro='Type "pay rent every month on the 1st at 9am" and the date and repeat are read from the title. Organise tasks in projects and sections, get reminders in the app, by email or as a push notification, and see exactly what changed in each task\'s history.',
        features=(
            Feature(
                title='Dates from plain words',
                text='Write the date, time or repeat in the title; accept the suggestion and it is filled in for you.',
            ),
            Feature(
                title='Repeating tasks',
                text='Every day, every other Monday, the last day of the month: from the due date or from when you finish.',
            ),
            Feature(
                title='Reminders',
                text='In the app, by email or on your phone, with Complete and Snooze right on the notification.',
            ),
            Feature(
                title='Projects, labels and states',
                text='Group tasks in projects and sections, tag them, and mark them In progress, On hold or blocked by other tasks.',
            ),
            Feature(
                title='Add tasks by email',
                text='Forward an email to your own address and it becomes a task, attachments included.',
            ),
            Feature(
                title='Comments, files and history',
                text='Discuss a task, attach files, and look back at every change that was made.',
            ),
        ),
        use_cases=(
            'Bills and chores that come back every month',
            'A project with sections and blockers',
            'Turning emails into things to do',
        ),
        free=(
            'A monthly allowance of tasks',
            'Projects, reminders, comments, search and the activity log',
        ),
        paid=('Tasks beyond the monthly allowance', 'Storing attached files, by size'),
        screenshots=(
            Screenshot(
                src='web/screenshots/todo/tasks.webp',
                alt='The All tasks list with nine tasks, showing due dates, a monthly repeat, priorities, labels, projects and states such as In progress, Blocked and On hold.',
                width=1280,
                height=1120,
                caption='Due dates, repeats, priorities, labels and states at a glance.',
            ),
            Screenshot(
                src='web/screenshots/todo/project.webp',
                alt='A project called Website redesign split into the sections Design, Build and Launch, each with its tasks.',
                width=1280,
                height=1160,
                caption='Projects with sections keep bigger jobs together, and a task waiting on another shows as Blocked.',
            ),
        ),
    ),
    WebApp(
        label='receipts',
        slug='receipts',
        category='FinanceApplication',
        tagline='Snap or forward receipts; the vendor, amount and date are read for you.',
        intro='Upload a photo or PDF, or forward the email it came in, and AI reads the vendor, amount, date and category. Keep vendors tidy, spot duplicates, run reports by vendor or category and export everything when tax time comes.',
        features=(
            Feature(
                title='AI reads the details',
                text='Vendor, amount, currency, date and category from a photo, a PDF or an email body.',
            ),
            Feature(
                title='Email intake',
                text='Your own address for receipts, with a list of accepted senders. Gmail forwarding works too.',
            ),
            Feature(
                title='Auto-crop, merge and shrink',
                text='Photos are cropped to the paper, long receipts in several photos become one, and files are shrunk to save storage.',
            ),
            Feature(
                title='Vendors and duplicates',
                text='Spellings of one vendor are grouped, and a receipt you already have is flagged.',
            ),
            Feature(
                title='Reports',
                text='Totals by vendor or category for any period, as XLSX, CSV or PDF. Currencies are never mixed.',
            ),
            Feature(
                title='Exports',
                text='Every file in zip folders by year and vendor, with a spreadsheet of what is in them.',
            ),
        ),
        use_cases=(
            'Expenses for a freelance business',
            'Keeping every receipt for taxes in one place',
            'Sending your accountant a tidy year',
        ),
        free=('Editing, search, merging, vendors and categories', 'CSV export and shrinking files'),
        paid=(
            "Reading a receipt with AI (refunded when the file can't be read)",
            'Auto-crop, and zip exports of every file',
            'Storing files, by size',
        ),
        screenshots=(
            Screenshot(
                src='web/screenshots/receipts/receipt.webp',
                alt="A receipt's page: the picture of the receipt on the left, and its vendor, date, amount, currency, category and payment method on the right.",
                width=1080,
                height=1005,
                caption='The picture next to the vendor, date, amount and category, all of them editable.',
            ),
            Screenshot(
                src='web/screenshots/receipts/reports.webp',
                alt='The Reports page: the total and the number of receipts for this year, and a table of totals by vendor with a share bar for each, with buttons to download XLSX, CSV or PDF.',
                width=940,
                height=780,
                caption='Totals by vendor or category for any period, as XLSX, CSV or PDF.',
            ),
        ),
    ),
    WebApp(
        label='short_url',
        slug='short-urls',
        tagline='Short links you can edit, with click statistics.',
        intro='Turn a long address into a short one and change where it points at any time. Add a password, an expiry date or a click limit, and see how many people followed it, from where and on which devices.',
        features=(
            Feature(
                title='Editable destinations',
                text='Printed the link already? Change where it goes without changing the link.',
            ),
            Feature(
                title='Your own alias',
                text='Choose the code yourself, like /s/spring-sale, instead of a random one.',
            ),
            Feature(
                title='Password, expiry and click limits',
                text='Protect a link, end it on a date or after a number of visits.',
            ),
            Feature(
                title='Statistics',
                text='Clicks and unique visitors over time, with countries, referrers, devices and browsers. Bots are filtered out.',
            ),
            Feature(
                title='Preview and QR code',
                text='Add a + to any link to see where it goes before following it, and download its QR code.',
            ),
            Feature(
                title='Kept safe',
                text='Anyone can report a link, and harmful destinations are blocked.',
            ),
        ),
        use_cases=(
            'A campaign link on a flyer',
            'Social media profiles',
            'Links you want to update later',
        ),
        free=(
            'Creating and following links, up to a generous number of active links',
            'Click counts',
        ),
        paid=(
            'Extras, once per link: a custom alias, a password, detailed statistics',
            'Active links beyond the free number',
        ),
        screenshots=(
            Screenshot(
                src='web/screenshots/short-urls/links.webp',
                alt="The list of short links with each one's destination, title, tags, status and number of clicks.",
                width=920,
                height=730,
                caption='Every link with its destination, tags and click count.',
            ),
            Screenshot(
                src='web/screenshots/short-urls/stats.webp',
                alt='The statistics page of a link: clicks and unique visitors, a bar chart of clicks over time, and the top referrers and countries.',
                width=920,
                height=940,
                caption='Clicks and unique visitors over time, with the top referrers and countries.',
            ),
        ),
    ),
    WebApp(
        label='qr_code',
        slug='qr-codes',
        tagline='QR codes for links, text and print, with scan counts.',
        intro='Make QR codes for websites, contact details or any text, choose their colours and download them for print or screen. A tracked code counts its scans, and a share link lets anyone see and download a code without an account.',
        features=(
            Feature(
                title='For any content',
                text='Web addresses, text, contact details: preview the code as you type.',
            ),
            Feature(
                title='Your colours and formats',
                text='Pick the colours and download a PNG ready for menus, cards, flyers and signs.',
            ),
            Feature(
                title='Scan counts',
                text='Tracked codes go through a short link, so you can see how often they are scanned.',
            ),
            Feature(
                title='Share by link or email',
                text='Send someone a page with the code and its download, with an expiry date. Revoke it at any time.',
            ),
        ),
        use_cases=(
            'A restaurant menu',
            'Business cards and posters',
            'Wi-Fi details or a contact card',
        ),
        free=(
            'Creating, editing and downloading QR codes',
            'Scan counts',
            'Sharing by link or email',
        ),
        paid=(),
        screenshots=(
            Screenshot(
                src='web/screenshots/qr-codes/codes.webp',
                alt='The QR codes list: four codes, each with a small picture of the code, its name and what it encodes.',
                width=920,
                height=580,
                caption='All your codes in one list, from web addresses to Wi-Fi details and contact cards.',
            ),
            Screenshot(
                src='web/screenshots/qr-codes/share.webp',
                alt='A shared QR code page: a large QR code for a restaurant menu, a Download PNG button and the address the code leads to.',
                width=700,
                height=750,
                caption='A share link shows anyone the code, with a download button and no account needed.',
            ),
        ),
    ),
    WebApp(
        label='world_time',
        slug='world-time',
        tagline='See the time everywhere at once, and pick a time that works.',
        intro='Add cities or time zones to tabs and see the hours of a day side by side, with daylight saving changes already worked out. Pick a time range and share it as an event: everyone who opens the link sees it in their own time zone.',
        features=(
            Feature(
                title='Day grid',
                text="Every location's hours lined up with your home city, working hours and nights shaded.",
            ),
            Feature(
                title='Tens of thousands of cities',
                text='Search by city in many spellings, by time zone, or by abbreviations like PST or CET.',
            ),
            Feature(
                title='Clock changes handled',
                text='Daylight saving is applied for the date you are looking at, with a warning when it is about to change.',
            ),
            Feature(
                title='Shared events',
                text="Turn a time range into a link that shows the time in each place, and in the visitor's own zone.",
            ),
        ),
        use_cases=(
            'Scheduling a call across continents',
            'Keeping family abroad in view',
            'Planning travel',
        ),
        free=('Everything: World Time is free',),
        paid=(),
        screenshots=(
            Screenshot(
                src='web/screenshots/world-time/grid-select.webp',
                still_src='web/screenshots/world-time/grid.webp',
                alt="The hours of one day for six cities side by side. A two-hour range is picked on New York's row and highlighted in every city, and the local times of that range are listed below.",
                width=1160,
                height=1145,
                caption='Click or drag across the hours to pick a time and see it in every city.',
            ),
            Screenshot(
                src='web/screenshots/world-time/event.webp',
                alt="A shared event page: the start and end in the visitor's own time zone, then the same time range in New York, São Paulo, London, Berlin, Mumbai and Tokyo.",
                width=800,
                height=810,
                caption='Anyone with the link sees the event in their own time zone.',
            ),
        ),
    ),
    WebApp(
        label='w9',
        slug='w9-tracker',
        category='FinanceApplication',
        tagline="Collect vendors' W-9s and get them to your accountant.",
        intro='Ask a vendor for a W-9 with a link they can upload to, receive them by email, or upload them yourself. The form is read for you, only the last four digits of a taxpayer ID are ever stored, and accounting gets a secure link instead of an email full of attachments.',
        features=(
            Feature(
                title='Request a W-9',
                text='Email a vendor a link; they upload the form without an account.',
            ),
            Feature(
                title='Read for you',
                text='Legal name, classification, address and signing date are filled in from the form.',
            ),
            Feature(
                title='Missing W-9s',
                text='See which vendors you paid this year, in Receipts, still have no W-9 on file.',
            ),
            Feature(
                title='Send to accounting',
                text='A link that opens only with a code emailed to your accountant, with a log of every download.',
            ),
            Feature(
                title='1099 decisions',
                text='Record whether each vendor needs a 1099, year by year.',
            ),
            Feature(
                title='Exports',
                text='All the forms in zip files, with a spreadsheet of the details and the 1099 decisions.',
            ),
        ),
        use_cases=(
            'A small business paying contractors',
            'Year-end 1099 preparation',
            'Answering your accountant in one link',
        ),
        free=(
            'Typing details in, requests, sending to accounting and 1099 decisions',
            'The CSV export',
        ),
        paid=('Reading a W-9 with AI', 'Zip exports of every form', 'Storing files, by size'),
        screenshots=(
            Screenshot(
                src='web/screenshots/w9-tracker/w9s.webp',
                alt="The W-9 Tracker list with three W-9s, each with its signing date, the total of that vendor's receipts this year and its status: two waiting to be sent and one already sent to accounting.",
                width=1040,
                height=530,
                caption='Every W-9 with its vendor, its signing date and what you paid that vendor this year.',
            ),
            Screenshot(
                src='web/screenshots/w9-tracker/missing.webp',
                alt='The Missing W-9 tab: three vendors with receipts this year and no W-9 on file, each with Request W-9, Upload W-9 and Not needed buttons.',
                width=1040,
                height=630,
                caption='Vendors you paid but have no W-9 for yet, with one click to request or upload it.',
            ),
        ),
    ),
)

BY_SLUG = {app.slug: app for app in APPS}
BY_LABEL = {app.label: app for app in APPS}


def find(slug: str) -> WebApp | None:
    return BY_SLUG.get(slug)
