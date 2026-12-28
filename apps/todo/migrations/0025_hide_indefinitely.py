# Hiding a task with no day to come back. The column has a database default, so the release still
# serving while this runs keeps inserting tasks.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('todo', '0024_hide_tasks'),
    ]

    operations = [
        migrations.AddField(
            model_name='task',
            name='hidden_indefinitely',
            field=models.BooleanField(db_default=False, default=False),
        ),
    ]
