"""The home page's own text: the steps, what is free and what uses credits, and the reasons to
choose ZipTrigo (moved from `pages/index.vue` of the old Nuxt site, issue #450).

Describe prices in words, never credit amounts: they are settings.
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Step:
    title: str
    text: str


@dataclass(frozen=True, slots=True)
class Reason:
    icon: str
    """Font Awesome classes."""
    title: str
    text: str


STEPS: tuple[Step, ...] = (
    Step(
        title='Create a free account',
        text='Sign up with your email, or with Google or Microsoft. '
        'New accounts start with free credits.',
    ),
    Step(
        title='Use any app',
        text="Every app is in the same account. Turn off the ones you don't need "
        'and order the rest your way.',
    ),
    Step(
        title='Pay only for what you use',
        text='Credits go on things that cost us something, like AI reading or storing files. '
        'You always see the price first.',
    ),
)

FREE_ITEMS: tuple[str, ...] = (
    'World Time, and creating, sharing and tracking QR codes',
    'Sending files, and asking others to send files to you',
    'Your first notes, a monthly allowance of tasks and a generous number of short links',
    'Editing, searching, sharing and exporting to CSV in every app',
)

PAID_ITEMS: tuple[str, ...] = (
    "Reading receipts and W-9s with AI, refunded when a file can't be read",
    'Storing files, by size, for as long as you keep them',
    'Extras such as a custom short link alias or detailed statistics, once per link',
    'Downloading every file of an app as zip files',
)

REASONS: tuple[Reason, ...] = (
    Reason(
        icon='fas fa-wallet',
        title='Credits, not subscriptions',
        text='No subscriptions, plans or tiers. When credits run out, the things that use them '
        'pause and you are told. The free parts keep working.',
    ),
    Reason(
        icon='fas fa-layer-group',
        title='Tools that work together',
        text='One vendor list for Receipts and W-9 Tracker, one notification bell, '
        'one balance, one place to sign in.',
    ),
    Reason(
        icon='fas fa-envelope',
        title='Email things in',
        text='Forward receipts, tasks and W-9s to your own private addresses, '
        'and choose which senders are accepted.',
    ),
    Reason(
        icon='fas fa-shield-halved',
        title='Private by default',
        text='Shared links are yours to revoke, location data is removed from images, '
        'and only the last 4 digits of a taxpayer ID are kept.',
    ),
    Reason(
        icon='fas fa-download',
        title='Your data, out any time',
        text='Export to CSV, XLSX, PDF or zip files. Nothing is locked in.',
    ),
    Reason(
        icon='fas fa-terminal',
        title='An API for every app',
        text='A documented API, so you can automate the apps from your own scripts.',
    ),
)
