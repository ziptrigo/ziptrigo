# Hiding a task from the lists until a day (issue #473). The columns are nullable or have a database
# default, so the release still serving while this runs keeps inserting tasks.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('todo', '0023_task_numbers_from_1'),
    ]

    operations = [
        migrations.AddField(
            model_name='task',
            name='hidden_until',
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='task',
            name='hide_before_amount',
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='task',
            name='hide_before_unit',
            field=models.CharField(blank=True, choices=[('day', 'days'), ('week', 'weeks'), ('month', 'months')], db_default='', default='', max_length=5),
        ),
        migrations.AlterField(
            model_name='taskevent',
            name='kind',
            field=models.CharField(choices=[('created', 'Created'), ('state', 'State changed'), ('closed', 'Closed'), ('reopened', 'Reopened'), ('resolution', 'Resolution changed'), ('title', 'Title changed'), ('description', 'Description edited'), ('checklist', 'Checklist item'), ('priority', 'Priority changed'), ('due', 'Due date changed'), ('labels', 'Labels changed'), ('hide', 'Hiding changed'), ('repeat', 'Repeat changed'), ('blocker_added', 'Blocker added'), ('blocker_removed', 'Blocker removed'), ('blocked', 'Blocked'), ('unblocked', 'Unblocked'), ('subtask_added', 'Subtask added'), ('subtask_removed', 'Subtask moved out'), ('subtask_closed', 'Subtask closed'), ('moved', 'Moved'), ('project', 'Project changed'), ('section', 'Section changed'), ('attachment_added', 'File attached'), ('attachment_removed', 'File removed'), ('attachment_renamed', 'File renamed'), ('trashed', 'Moved to the Trash'), ('restored', 'Restored')], max_length=24),
        ),
    ]
