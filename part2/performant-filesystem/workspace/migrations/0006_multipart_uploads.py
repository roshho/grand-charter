from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workspace', '0005_adaptive_indexing'),
    ]

    operations = [
        migrations.AddField(
            model_name='upload',
            name='multipart_id',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='upload',
            name='object_blob',
            field=models.CharField(blank=True, max_length=64),
        ),
    ]
