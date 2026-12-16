from itertools import batched

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


def record_existing_versions(apps, schema_editor):
    database = schema_editor.connection.alias
    items = apps.get_model('workspace', 'Item').objects.using(database).filter(kind='file')
    versions = apps.get_model('workspace', 'FileVersion').objects.using(database)
    columns = items.values_list('pk', 'revision', 'blob', 'size', 'media_type', 'updated_at')
    for batch in batched(columns.iterator(chunk_size=500), 500):
        versions.bulk_create([
            versions.model(item_id=item, revision=revision, blob=blob, size=size, media_type=media_type, created_at=at)
            for item, revision, blob, size, media_type, at in batch
        ])


class Migration(migrations.Migration):

    dependencies = [
        ('workspace', '0003_move_audit'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='FileVersion',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('revision', models.UUIDField()),
                ('blob', models.CharField(max_length=64)),
                ('size', models.PositiveBigIntegerField()),
                ('media_type', models.CharField(max_length=120)),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('editor', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
                ('item', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='versions', to='workspace.item')),
            ],
            options={
                'ordering': ['-created_at', '-id'],
                'indexes': [models.Index(fields=['item', '-created_at', '-id'], name='file_version_history_idx')],
                'constraints': [models.UniqueConstraint(fields=('item', 'revision'), name='unique_file_version')],
            },
        ),
        migrations.RunPython(record_existing_versions, migrations.RunPython.noop),
    ]
