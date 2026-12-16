from django.db import migrations


def create_metric(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("""
            CREATE VIEW workspace_indexer_scale AS
            SELECT COUNT(*) FILTER (WHERE state = 'leased' AND lease_until > now()) +
                CEIL(COUNT(*) FILTER (WHERE state = 'pending' OR lease_until <= now()) /
                    CASE WHEN MIN(enqueued_at) FILTER (WHERE state = 'pending' OR lease_until <= now())
                        < now() - interval '15 seconds' THEN 1.0 ELSE 4.0 END) AS replicas
            FROM workspace_indexjob
            WHERE state IN ('pending', 'leased')
        """)


def drop_metric(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("DROP VIEW workspace_indexer_scale")


class Migration(migrations.Migration):
    dependencies = [("workspace", "0009_filename_prefix")]
    operations = [migrations.RunPython(create_metric, drop_metric)]
