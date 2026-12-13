"""Billing's part of "Download your data" (issue #416): the balance, the full ledger, the promo
codes redeemed and the welcome credits, as the Credits page shows them. Registered with
`apps.core.account_export` from `BillingConfig.ready()`, with the two things `core` can't know
about credits (how to read a balance and which exception means "not enough").

Field names follow the credit usage API (`GET /api/billing/usage`: `balance`) where it has the
field. A promo redemption names the code (the user typed it and the ledger line shows it) and its
campaign (also in the ledger line); staff notes, caps and eligibility rules stay out.
"""

from collections.abc import Callable, Iterator
from typing import Any

from apps.core import account_export as registry
from apps.core import account_export_schema as s

from .models import (
    CreditAccount,
    CreditTransaction,
    CreditTransactionType,
    PromoRedemption,
    PromoRedemptionSource,
    PromoRedemptionStatus,
    WelcomeCredit,
)
from .models.welcome import WelcomeCreditStatus, WelcomeRefusal
from .services import InsufficientCreditsError, add_credits, get_balance, spend_credits


def _refund(user, credits: int, description: str, source: str) -> None:
    """Give credits back for an export whose own app's exporter is gone (the fallback of
    `core`'s lifecycle): the same ledger line the app's own `refund` writes."""
    add_credits(
        user,
        credits,
        tx_type=CreditTransactionType.REFUND,
        description=description,
        source=source,
    )


def file_charging(
    source: str,
) -> tuple[Callable[[Any, int, str], None], Callable[[Any, int, str], None]]:
    """The `charge` and `refund` hooks of an app with files (`AccountExporter.charge` / `.refund`):
    spend and give back credits with `source=<the app's label>` on the ledger, with the description
    `core` gives (`Data export: 12 Receipts file(s)`). They run inside the one transaction `core`
    opens for the whole export, so a refused charge (the balance can't pay: billing's
    `InsufficientCreditsError`, which is what `core` is told to expect) undoes every app's charge.
    Products import this instead of each writing the same two functions."""

    def charge(user: Any, credits: int, description: str) -> None:
        spend_credits(user, credits, description=description, source=source)

    def refund(user: Any, credits: int, description: str) -> None:
        add_credits(
            user,
            credits,
            tx_type=CreditTransactionType.REFUND,
            description=description,
            source=source,
        )

    return charge, refund


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _account(context: registry.ExportContext) -> Iterator[registry.Record]:
    account = CreditAccount.objects.filter(user=context.user).first()
    yield {
        'balance': account.balance if account else 0,
        'updated_at': _iso(account.updated_at) if account else None,
    }


def _transactions(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        CreditTransaction.objects.filter(user=context.user)
        .order_by('created_at', 'pk')
        .iterator(chunk_size=1000)
    )
    for transaction in queryset:
        yield {
            'id': transaction.pk,
            'amount': transaction.amount,
            'type': transaction.type,
            'description': transaction.description,
            'app': transaction.source or None,
            'created_at': _iso(transaction.created_at),
        }


def _promo_redemptions(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        PromoRedemption.objects.filter(user=context.user)
        .select_related('code')
        .order_by('created_at', 'pk')
        .iterator(chunk_size=500)
    )
    for redemption in queryset:
        yield {
            'id': str(redemption.pk),
            'code': redemption.code.code,
            'campaign': redemption.code.campaign or None,
            'status': redemption.status,
            'source': redemption.source,
            'credits': redemption.credits,
            'ledger_transaction_id': redemption.transaction_id,
            'created_at': _iso(redemption.created_at),
            'granted_at': _iso(redemption.granted_at),
            'released_at': _iso(redemption.released_at),
        }


def _welcome_credit(context: registry.ExportContext) -> Iterator[registry.Record]:
    welcome = WelcomeCredit.objects.filter(user=context.user).first()
    if welcome is None:
        return
    yield {
        'status': welcome.status,
        'reason': welcome.reason or None,
        'credits': welcome.credits,
        'ledger_transaction_id': welcome.transaction_id,
        'created_at': _iso(welcome.created_at),
        'decided_at': _iso(welcome.decided_at),
    }


ACCOUNT_SCHEMA = s.obj(
    {
        'balance': s.integer(description='Credits you have now.'),
        'updated_at': s.datetime(nullable=True, description='When the balance last changed.'),
    }
)
TRANSACTION_SCHEMA = s.obj(
    {
        'id': s.integer(),
        'amount': s.integer(description='Credits added (positive) or spent (negative).'),
        'type': s.string(enum=[value for value, _ in CreditTransactionType.choices]),
        'description': s.string(),
        'app': s.string(nullable=True, description='The app that caused it; null for staff.'),
        'created_at': s.datetime(nullable=True),
    }
)
REDEMPTION_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'code': s.string(),
        'campaign': s.string(nullable=True),
        'status': s.string(enum=[value for value, _ in PromoRedemptionStatus.choices]),
        'source': s.string(enum=[value for value, _ in PromoRedemptionSource.choices]),
        'credits': s.integer(),
        'ledger_transaction_id': s.integer(nullable=True),
        'created_at': s.datetime(nullable=True),
        'granted_at': s.datetime(nullable=True),
        'released_at': s.datetime(nullable=True),
    }
)
WELCOME_SCHEMA = s.obj(
    {
        'status': s.string(enum=[value for value, _ in WelcomeCreditStatus.choices]),
        'reason': s.string(nullable=True, enum=[value for value, _ in WelcomeRefusal.choices]),
        'credits': s.integer(),
        'ledger_transaction_id': s.integer(nullable=True),
        'created_at': s.datetime(nullable=True),
        'decided_at': s.datetime(nullable=True),
    }
)


def register() -> None:
    registry.register(
        registry.AccountExporter(
            label='billing',
            name='Billing',
            record_types=(
                registry.RecordType(
                    name='account',
                    schema=ACCOUNT_SCHEMA,
                    records=_account,
                    single=True,
                    description='Your credit balance.',
                ),
                registry.RecordType(
                    name='transactions',
                    schema=TRANSACTION_SCHEMA,
                    records=_transactions,
                    description='The full ledger: every credit added or spent, oldest first.',
                ),
                registry.RecordType(
                    name='promo_redemptions',
                    schema=REDEMPTION_SCHEMA,
                    records=_promo_redemptions,
                    description='The promo codes you used.',
                ),
                registry.RecordType(
                    name='welcome_credit',
                    schema=WELCOME_SCHEMA,
                    records=_welcome_credit,
                    single=True,
                    description='The welcome credits of your account (null if it had none).',
                ),
            ),
            held_back=('what staff wrote about promo codes (notes, limits and who may use them).',),
        )
    )
    registry.register_credits(
        registry.Credits(balance=get_balance, insufficient=InsufficientCreditsError, refund=_refund)
    )
