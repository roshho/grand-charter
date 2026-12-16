import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workspace', '0004_file_versions'),
    ]

    operations = [
        migrations.CreateModel(
            name='IndexPool',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('requested_workers', models.PositiveSmallIntegerField(null=True)),
                ('min_workers', models.PositiveSmallIntegerField(default=1)),
                ('max_workers', models.PositiveSmallIntegerField(default=4)),
                ('target_workers', models.PositiveSmallIntegerField(default=1)),
                ('owner', models.UUIDField(null=True)),
                ('heartbeat_at', models.DateTimeField(null=True)),
                ('workers', models.JSONField(default=list)),
            ],
        ),
        migrations.AddField(
            model_name='indexjob',
            name='enqueued_at',
            field=models.DateTimeField(default=django.utils.timezone.now),
        ),
        migrations.AddField(
            model_name='indexjob',
            name='failure_reason',
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name='indexjob',
            name='finished_at',
            field=models.DateTimeField(null=True),
        ),
        migrations.AddField(
            model_name='indexjob',
            name='lease_worker',
            field=models.UUIDField(null=True),
        ),
        migrations.AddIndex(
            model_name='indexjob',
            index=models.Index(condition=models.Q(('state__in', ('ready', 'failed'))), fields=['state', '-finished_at', '-id'], name='index_job_finished_idx'),
        ),
    ]
