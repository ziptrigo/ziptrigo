/**
 * The questions visitors ask before signing up, as the home page answers them.
 *
 * This file is the single source of the FAQ: `components/FaqSection.vue` shows it and
 * `pages/index.vue` publishes the same text as `FAQPage` structured data, so the two can never
 * disagree. Answers are plain text (a URL in one is made a link when shown), because the structured
 * data must carry exactly what the visitor reads.
 *
 * Keep the data answers in step with the Privacy Policy and the Terms of Use in the app
 * (`/privacy/` and `/terms/`), and describe costs in words, never credit amounts: prices are
 * settings that can change (see `data/apps.ts`).
 */

export interface FaqItem {
  /** Anchor of the question inside the page (`/#phone-app`). */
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
      + 'use them. When credits run low, the things that use them pause and you are told, so you can '
      + 'top up when you want to. The free parts keep working.',
  },
  {
    id: 'delete-data',
    question: 'Can I delete my data?',
    answer:
      'Yes, it is your data. You can delete what you add in any of the apps, and links you share '
      + 'can be revoked at any time. Some apps keep deleted items in a Trash first, so a mistake can '
      + 'be undone: in Notes, for example, you can restore them for 30 days. You can also export '
      + 'everything to CSV, XLSX, PDF or zip files first. The Privacy Policy has the details on how '
      + 'your data is handled.',
  },
  {
    id: 'data-storage',
    question: 'Where is my data stored?',
    answer:
      'In your ZipTrigo account, on our servers, with uploaded files in secure storage. Only you can '
      + 'see what is yours, unless you choose to share a link. Location data is removed from images, and '
      + 'only the last 4 digits of a taxpayer ID are stored. The Privacy Policy has the details.',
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
    id: 'why',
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
