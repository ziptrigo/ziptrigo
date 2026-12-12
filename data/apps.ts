import type { Component } from 'vue'
import {
  Clock,
  FileSignature,
  ListTodo,
  Link,
  QrCode,
  Receipt,
  Send,
  StickyNote,
} from '@lucide/vue'

/**
 * Every ZipTrigo app, as the website describes it.
 *
 * This file is the single source for the home page cards, the per-app pages
 * (`pages/apps/[slug].vue`), the navigation and the prerendered routes. Keep it in step with
 * the apps themselves (the `ziptrigo-apps` repository): a new app, or a change to what one
 * does or costs, is a change here.
 *
 * Costs are described in words, not credit amounts: prices are settings that can change, and
 * the signed-in Costs page in the app is the place that always shows the current ones.
 */

export interface Feature {
  title: string
  text: string
}

export interface ZipTrigoApp {
  slug: string
  name: string
  icon: Component
  /** Path of the app inside app.ziptrigo.com. */
  appPath: string
  /** One line, shown on cards and as the page's subtitle. */
  tagline: string
  /** Two or three sentences for the top of the app's page. */
  intro: string
  features: Feature[]
  useCases: string[]
  free: string[]
  paid: string[]
}

export const apps: ZipTrigoApp[] = [
  {
    slug: 'file-transfer',
    name: 'File Transfer',
    icon: Send,
    appPath: '/transfer/',
    tagline: 'Send large files with a link, and ask others to send files to you.',
    intro:
      'Upload files of any type, share one link, and decide how long it lives, how many times it can be '
      + 'downloaded and whether it needs a password. Need files from someone else? Send them a request '
      + 'link and their uploads land in your account.',
    features: [
      {
        title: 'Big uploads that resume',
        text: 'Files go straight to secure storage in parts. If the connection drops, pick up where you left off.',
      },
      {
        title: 'Your link, your rules',
        text: 'Set an expiry date, a download limit or a password. Disable, re-enable or delete it at any time.',
      },
      {
        title: 'Previews before downloading',
        text: 'Recipients can look at images, PDFs and text files before they download them.',
      },
      {
        title: 'Request files from others',
        text: 'Share an upload link with anyone, only signed-in people or specific addresses, with limits on size and count.',
      },
      {
        title: 'Download all as a zip',
        text: 'One click packs every file of a transfer into a single zip.',
      },
      {
        title: 'A log of every download',
        text: 'See when your files were downloaded, and get a QR code of the link for printed material.',
      },
    ],
    useCases: [
      'Send a photo shoot or a video to a client',
      'Collect documents from several people in one place',
      'Hand over files that are too big for email',
    ],
    free: ['Sending a transfer', 'Requesting files from others', '"Download all" as a zip'],
    paid: ['Keeping files available: a small daily storage charge, by size, while a transfer is active'],
  },
  {
    slug: 'notes',
    name: 'Notes',
    icon: StickyNote,
    appPath: '/notes/',
    tagline: 'Markdown notes with tags, history and links you can share.',
    intro:
      'Write in Markdown with a live preview: tables, checklists and code with syntax colouring. Every '
      + 'save is kept in the history, so nothing is lost, and a note can be shared read-only or '
      + 'editable with a link.',
    features: [
      {
        title: 'Live preview',
        text: 'See the formatted note as you type, side by side or on its own.',
      },
      {
        title: 'Version history',
        text: 'Look at any earlier version and restore it. Two people editing at once never overwrite each other silently.',
      },
      {
        title: 'Share by link',
        text: 'Read-only or editable links, with an expiry date and a QR code. Revoke them whenever you like.',
      },
      {
        title: 'Images in notes',
        text: 'Paste, drop or upload images. Location and camera data are removed, and big photos are shrunk.',
      },
      {
        title: 'Tags, search and saved filters',
        text: 'Find any note by its words, tags or when it changed, and save the searches you repeat.',
      },
      {
        title: 'Archive and Trash',
        text: 'Keep the list tidy without losing anything; restore from the Trash for 30 days.',
      },
    ],
    useCases: [
      'Meeting notes and checklists',
      'A shared shopping list or packing list',
      'Code snippets and how-tos you keep coming back to',
    ],
    free: ['Your first notes, for as long as they live', 'Tags, history, sharing, search and saved filters'],
    paid: ['Notes beyond the free ones, with a yearly renewal', 'Storing images, by size'],
  },
  {
    slug: 'todo',
    name: 'To-do',
    icon: ListTodo,
    appPath: '/todo/',
    tagline: 'Tasks with due dates, repeats, reminders and projects.',
    intro:
      'Type "pay rent every month on the 1st at 9am" and the date and repeat are read from the title. '
      + 'Organise tasks in projects and sections, get reminders in the app, by email or as a push '
      + 'notification, and see exactly what changed in each task\'s history.',
    features: [
      {
        title: 'Dates from plain words',
        text: 'Write the date, time or repeat in the title; accept the suggestion and it is filled in for you.',
      },
      {
        title: 'Repeating tasks',
        text: 'Every day, every other Monday, the last day of the month: from the due date or from when you finish.',
      },
      {
        title: 'Reminders',
        text: 'In the app, by email or on your phone, with Complete and Snooze right on the notification.',
      },
      {
        title: 'Projects, labels and states',
        text: 'Group tasks in projects and sections, tag them, and mark them In progress, On hold or blocked by other tasks.',
      },
      {
        title: 'Add tasks by email',
        text: 'Forward an email to your own address and it becomes a task, attachments included.',
      },
      {
        title: 'Comments, files and history',
        text: 'Discuss a task, attach files, and look back at every change that was made.',
      },
    ],
    useCases: [
      'Bills and chores that come back every month',
      'A project with sections and blockers',
      'Turning emails into things to do',
    ],
    free: ['A monthly allowance of tasks', 'Projects, reminders, comments, search and the activity log'],
    paid: ['Tasks beyond the monthly allowance', 'Storing attached files, by size'],
  },
  {
    slug: 'receipts',
    name: 'Receipts',
    icon: Receipt,
    appPath: '/receipts/',
    tagline: 'Snap or forward receipts; the vendor, amount and date are read for you.',
    intro:
      'Upload a photo or PDF, or forward the email it came in, and AI reads the vendor, amount, date '
      + 'and category. Keep vendors tidy, spot duplicates, run reports by vendor or category and '
      + 'export everything when tax time comes.',
    features: [
      {
        title: 'AI reads the details',
        text: 'Vendor, amount, currency, date and category from a photo, a PDF or an email body.',
      },
      {
        title: 'Email intake',
        text: 'Your own address for receipts, with a list of accepted senders. Gmail forwarding works too.',
      },
      {
        title: 'Auto-crop, merge and shrink',
        text: 'Photos are cropped to the paper, long receipts in several photos become one, and files are shrunk to save storage.',
      },
      {
        title: 'Vendors and duplicates',
        text: 'Spellings of one vendor are grouped, and a receipt you already have is flagged.',
      },
      {
        title: 'Reports',
        text: 'Totals by vendor or category for any period, as XLSX, CSV or PDF. Currencies are never mixed.',
      },
      {
        title: 'Exports',
        text: 'Every file in zip folders by year and vendor, with a spreadsheet of what is in them.',
      },
    ],
    useCases: [
      'Expenses for a freelance business',
      'Keeping every receipt for taxes in one place',
      'Sending your accountant a tidy year',
    ],
    free: ['Editing, search, merging, vendors and categories', 'CSV export and shrinking files'],
    paid: [
      'Reading a receipt with AI (refunded when the file can\'t be read)',
      'Auto-crop, and zip exports of every file',
      'Storing files, by size',
    ],
  },
  {
    slug: 'short-urls',
    name: 'Short URLs',
    icon: Link,
    appPath: '/links/',
    tagline: 'Short links you can edit, with click statistics.',
    intro:
      'Turn a long address into a short one and change where it points at any time. Add a password, '
      + 'an expiry date or a click limit, and see how many people followed it, from where and on '
      + 'which devices.',
    features: [
      {
        title: 'Editable destinations',
        text: 'Printed the link already? Change where it goes without changing the link.',
      },
      {
        title: 'Your own alias',
        text: 'Choose the code yourself, like /s/spring-sale, instead of a random one.',
      },
      {
        title: 'Password, expiry and click limits',
        text: 'Protect a link, end it on a date or after a number of visits.',
      },
      {
        title: 'Statistics',
        text: 'Clicks and unique visitors over time, with countries, referrers, devices and browsers. Bots are filtered out.',
      },
      {
        title: 'Preview and QR code',
        text: 'Add a + to any link to see where it goes before following it, and download its QR code.',
      },
      {
        title: 'Kept safe',
        text: 'Anyone can report a link, and harmful destinations are blocked.',
      },
    ],
    useCases: ['A campaign link on a flyer', 'Social media profiles', 'Links you want to update later'],
    free: ['Creating and following links, up to a generous number of active links', 'Click counts'],
    paid: [
      'Extras, once per link: a custom alias, a password, detailed statistics',
      'Active links beyond the free number',
    ],
  },
  {
    slug: 'qr-codes',
    name: 'QR Codes',
    icon: QrCode,
    appPath: '/qr/',
    tagline: 'QR codes for links, text and print, with scan counts.',
    intro:
      'Make QR codes for websites, contact details or any text, choose their colours and download them '
      + 'for print or screen. A tracked code counts its scans, and a share link lets anyone see and '
      + 'download a code without an account.',
    features: [
      {
        title: 'For any content',
        text: 'Web addresses, text, contact details: preview the code as you type.',
      },
      {
        title: 'Your colours and formats',
        text: 'Pick the colours and download a PNG ready for menus, cards, flyers and signs.',
      },
      {
        title: 'Scan counts',
        text: 'Tracked codes go through a short link, so you can see how often they are scanned.',
      },
      {
        title: 'Share by link or email',
        text: 'Send someone a page with the code and its download, with an expiry date. Revoke it at any time.',
      },
    ],
    useCases: ['A restaurant menu', 'Business cards and posters', 'Wi-Fi details or a contact card'],
    free: ['Creating, editing and downloading QR codes', 'Scan counts', 'Sharing by link or email'],
    paid: [],
  },
  {
    slug: 'world-time',
    name: 'World Time',
    icon: Clock,
    appPath: '/time/',
    tagline: 'See the time everywhere at once, and pick a time that works.',
    intro:
      'Add cities or time zones to tabs and see the hours of a day side by side, with daylight saving '
      + 'changes already worked out. Pick a time range and share it as an event: everyone who opens '
      + 'the link sees it in their own time zone.',
    features: [
      {
        title: 'Day grid',
        text: 'Every location\'s hours lined up with your home city, working hours and nights shaded.',
      },
      {
        title: 'Tens of thousands of cities',
        text: 'Search by city in many spellings, by time zone, or by abbreviations like PST or CET.',
      },
      {
        title: 'Clock changes handled',
        text: 'Daylight saving is applied for the date you are looking at, with a warning when it is about to change.',
      },
      {
        title: 'Shared events',
        text: 'Turn a time range into a link that shows the time in each place, and in the visitor\'s own zone.',
      },
    ],
    useCases: ['Scheduling a call across continents', 'Keeping family abroad in view', 'Planning travel'],
    free: ['Everything: World Time is free'],
    paid: [],
  },
  {
    slug: 'w9-tracker',
    name: 'W-9 Tracker',
    icon: FileSignature,
    appPath: '/w9/',
    tagline: 'Collect vendors\' W-9s and get them to your accountant.',
    intro:
      'Ask a vendor for a W-9 with a link they can upload to, receive them by email, or upload them '
      + 'yourself. The form is read for you, only the last four digits of a taxpayer ID are ever '
      + 'stored, and accounting gets a secure link instead of an email full of attachments.',
    features: [
      {
        title: 'Request a W-9',
        text: 'Email a vendor a link; they upload the form without an account.',
      },
      {
        title: 'Read for you',
        text: 'Legal name, classification, address and signing date are filled in from the form.',
      },
      {
        title: 'Missing W-9s',
        text: 'See which vendors you paid this year, in Receipts, still have no W-9 on file.',
      },
      {
        title: 'Send to accounting',
        text: 'A link that opens only with a code emailed to your accountant, with a log of every download.',
      },
      {
        title: '1099 decisions',
        text: 'Record whether each vendor needs a 1099, year by year.',
      },
      {
        title: 'Exports',
        text: 'All the forms in zip files, with a spreadsheet of the details and the 1099 decisions.',
      },
    ],
    useCases: [
      'A small business paying contractors',
      'Year-end 1099 preparation',
      'Answering your accountant in one link',
    ],
    free: [
      'Typing details in, requests, sending to accounting and 1099 decisions',
      'The CSV export',
    ],
    paid: ['Reading a W-9 with AI', 'Zip exports of every form', 'Storing files, by size'],
  },
]

export function findApp(slug: string): ZipTrigoApp | undefined {
  return apps.find((app) => app.slug === slug)
}
