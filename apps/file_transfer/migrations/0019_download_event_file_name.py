from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('file_transfer', '0018_albums_help_text_ready'),
    ]

    operations = [
        migrations.AddField(
            model_name='downloadevent',
            name='file_name',
            field=models.CharField(blank=True, db_default='', default='', help_text='The name of a file removed since it was downloaded; empty otherwise.', max_length=255),
        ),
    ]
