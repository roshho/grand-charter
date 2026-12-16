from django.urls import path

from . import editing, versions, wopi


urlpatterns = [
    path("items/<uuid:item_id>/preview/", editing.preview, name="preview"),
    path("items/<uuid:item_id>/preview/content/", editing.preview_content, name="preview_content"),
    path("items/<uuid:item_id>/edit-text/", editing.edit_text, name="edit_text"),
    path("items/<uuid:item_id>/edit-word/", wopi.edit_word, name="edit_word"),
    path("items/<uuid:item_id>/versions/", versions.history, name="file-versions"),
    path("items/<uuid:item_id>/versions/<uuid:revision>/download/", versions.download, name="file-version-download"),
    path("items/<uuid:item_id>/versions/<uuid:revision>/restore/", versions.restore, name="file-version-restore"),
    path("wopi/files/<uuid:item_id>", wopi.wopi_file, name="wopi_file"),
    path("wopi/files/<uuid:item_id>/contents", wopi.wopi_contents, name="wopi_contents"),
]
