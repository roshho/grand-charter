from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models


class AddFolderIndex(AddIndexConcurrently):
    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == "postgresql":
            return super().database_forwards(app_label, schema_editor, from_state, to_state)
        return migrations.AddIndex.database_forwards(self, app_label, schema_editor, from_state, to_state)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == "postgresql":
            return super().database_backwards(app_label, schema_editor, from_state, to_state)
        return migrations.AddIndex.database_backwards(self, app_label, schema_editor, from_state, to_state)


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("workspace", "0006_multipart_uploads")]
    operations = [
        AddFolderIndex(
            model_name="item",
            index=models.Index(fields=["parent", "kind", "name", "id"], name="item_folder_page_idx"),
        ),
    ]
