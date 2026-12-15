from django.db import migrations


def retry_legacy_documents(apps, schema_editor):
    jobs = apps.get_model("workspace", "IndexJob").objects.using(schema_editor.connection.alias)
    jobs.filter(document_format="doc", state="failed").update(state="pending")


class Migration(migrations.Migration):
    dependencies = [("workspace", "0001_initial")]
    operations = [migrations.RunPython(retry_legacy_documents, migrations.RunPython.noop)]
