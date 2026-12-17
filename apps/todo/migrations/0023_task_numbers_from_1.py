from django.db import migrations, models


class Migration(migrations.Migration):
    """A new account's first task is number 1 (issue #431; it was 1000).

    Only the default of `TodoAccount.next_task_number` changes, which Django applies in Python:
    no SQL runs and every existing account keeps the counter it has.
    """

    dependencies = [
        ('todo', '0022_shrink_images'),
    ]

    operations = [
        migrations.AlterField(
            model_name='todoaccount',
            name='next_task_number',
            field=models.PositiveIntegerField(default=1, editable=False),
        ),
    ]
