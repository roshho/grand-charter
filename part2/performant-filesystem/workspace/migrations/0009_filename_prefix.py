from django.db import migrations


def create_index(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("""
            CREATE INDEX CONCURRENTLY item_filename_prefix_idx
            ON workspace_item (lower(name) text_pattern_ops) WHERE kind = 'file'
        """)


def drop_index(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("DROP INDEX CONCURRENTLY item_filename_prefix_idx")


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("workspace", "0008_archive_and_index_replicas")]
    operations = [migrations.RunPython(create_index, drop_index)]
