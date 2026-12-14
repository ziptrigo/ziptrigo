/**
 * The questions visitors ask before signing up, as the FAQ page answers them.
 *
 * This file is the single source of the FAQ: `components/FaqSection.vue` shows it and
 * `pages/faq.vue` publishes the same text as `FAQPage` structured data, so the two can never
 * disagree. Answers are plain text (a URL in one is made a link when shown), because the structured
 * data must carry exactly what the visitor reads.
 *
 * Keep the data answers in step with the Privacy Policy and the Terms of Use in the app
 * (`/privacy/` and `/terms/`), and describe costs in words, never credit amounts: prices are
 * settings that can change (see `data/apps.ts`).
 */

export interface FaqItem {
  /** Anchor of the question inside the page (`/faq#phone-app`). */
  id: string
  question: string
  answer: string
}

export const faqs: FaqItem[] = [
  {
    id: 'free',
    question: 'Is it really free to start? What happens when credits run out?',
    answer:
      'Yes. Creating an account is free, new accounts start with free credits, and a lot of ZipTrigo '
      + 'costs nothing at all, like World Time, QR codes and sending files. Credits go only on things '
      + 'that cost us something, like AI reading or storing files, and you see the price before you '
      + 'use them. When your credits run out, the things that use them pause and you are told, and '
      + 'the free parts keep working. Files you have stored are kept for a grace period, and after '
      + 'that they may be deleted unless you get more credits, so keep your own copies of anything '
      + 'important.',
  },
  {
    id: 'delete-data',
    question: 'Can I delete my data?',
    answer:
      'Yes, it is your data. You can delete what you add in any of the apps, and links you share '
      + 'can be revoked at any time. Some apps keep deleted items in a Trash first, so a mistake can '
      + 'be undone: in Notes, for example, you can restore them for 30 days by default. Several apps '
      + 'also let you export your data first, like receipts and W-9s as spreadsheets or zip files. '
      + 'To delete your whole account and everything in it, write to the contact address in the '
      + 'Privacy Policy from the email address of your account, and it is handled within 30 days. '
      + 'The Privacy Policy has the details on how your data is handled.',
  },
  {
    id: 'data-storage',
    question: 'Where is my data stored?',
    answer:
      'In your ZipTrigo account, on our servers in the United States, with uploaded files in private '
      + 'storage. Other people only see what you choose to share or send them, and we never sell your '
      + 'data. Some features send content to AI models to read it, like receipts, W-9s and the title '
      + 'of a task, as the Privacy Policy explains. Location data is removed from images you add to '
      + 'notes. A W-9 is stored as you uploaded it, and only the last 4 digits of its taxpayer number '
      + 'are kept in the W-9 Tracker\'s fields. The Privacy Policy has the details.',
  },
  {
    id: 'one-app',
    question: 'Can I use just one app?',
    answer:
      'Of course. Every app works on its own, with no plan to pick and nothing extra to pay for the '
      + 'ones you skip. Apps share your account, credits and settings, and you can turn off the ones '
      + 'you don\'t need in the settings, and put the rest in the order you like.',
  },
  {
    id: 'phone-app',
    question: 'Is there a phone app?',
    answer:
      'Yes for Android, and soon for iPhone. The website is also optimized for mobile and works '
      + 'great in your phone\'s browser, so you can use every app from your phone today.',
  },
  {
    id: 'why-built',
    question: 'Why did you do this?',
    answer:
      'These apps solve problems I had day to day, and the solutions that exist are usually paid, '
      + 'or didn\'t quite solve the problem the way I wanted, like missing the features I liked. So I '
      + 'made the first app, QR Codes, and kept adding the ones that made sense. I use every one of '
      + 'them myself or for my wife\'s business. Not everyone needs all of them, so they are easy to '
      + 'turn off in the settings.',
  },
  {
    id: 'open-source',
    question: 'Why make it open source?',
    answer:
      'As a way to give back. I\'ve been using open source for as long as I can remember, and '
      + 'ZipTrigo is built on the shoulders of it. The code of the apps is public, under the MIT '
      + 'license, at https://github.com/ziptrigo/ziptrigo-apps and anyone is welcome to look at it.',
  },
]

/**
 * Ids used elsewhere on the page (`NavBar.vue`, `FooterSection.vue`, and the sections of `FaqSection.vue`), which an FAQ
 * id must not reuse: an id is unique within a page, and a clash would make the FAQ item impossible
 * to link to. The build fails if one does.
 */
const RESERVED_IDS = ['main', 'apps', 'how', 'why', 'faq', 'mobile-nav', 'footer-apps', 'footer-account']

for (const [index, { id }] of faqs.entries()) {
  if (RESERVED_IDS.includes(id) || id.endsWith('-title')) {
    throw new Error(`FAQ id "${id}" is already used by the page layout`)
  }
  if (faqs.findIndex((item) => item.id === id) !== index) {
    throw new Error(`FAQ id "${id}" is used twice`)
  }
}

/** The FAQ as schema.org `FAQPage` structured data, with the same text the page shows. */
export function faqPageJsonLd(items: FaqItem[] = faqs) {
  return {
    '@context': 'https://schema.org',
    '@type': 'FAQPage',
    mainEntity: items.map((item) => ({
      '@type': 'Question',
      name: item.question,
      acceptedAnswer: { '@type': 'Answer', text: item.answer },
    })),
  }
}
