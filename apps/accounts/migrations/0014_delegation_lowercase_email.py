from django.db import migrations, models
from django.db.models.functions import Lower


def lower_invited_emails(apps, schema_editor):
    """Store every invited address lower-cased, whole (issue #422 review): the lookups are plain
    equalities now. The live-grant constraint was on `Lower(invited_email)`, so two live rows can't
    collide once lower-cased; a revoked row may, and the constraint ignores those."""
    AccountDelegation = apps.get_model('accounts', 'AccountDelegation')
    AccountDelegation.objects.exclude(invited_email=Lower('invited_email')).update(
        invited_email=Lower('invited_email')
    )


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0013_account_delegation'),
    ]

    operations = [
        migrations.RunPython(lower_invited_emails, migrations.RunPython.noop),
        migrations.RemoveConstraint(
            model_name='accountdelegation',
            name='accounts_delegation_one_live_per_address',
        ),
        migrations.AddConstraint(
            model_name='accountdelegation',
            constraint=models.UniqueConstraint(
                models.F('grantor'),
                models.F('invited_email'),
                condition=models.Q(('revoked_at__isnull', True)),
                name='accounts_delegation_one_live_per_address',
            ),
        ),
        migrations.AddIndex(
            model_name='accountdelegation',
            index=models.Index(fields=['invited_email', 'revoked_at'], name='acc_deleg_invited_idx'),
        ),
    ]
