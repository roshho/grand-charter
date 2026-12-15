from django.urls import path

from . import editing, wopi


urlpatterns = [
    path("items/<uuid:item_id>/preview/", editing.preview, name="preview"),
    path("items/<uuid:item_id>/preview/content/", editing.preview_content, name="preview_content"),
    path("items/<uuid:item_id>/edit-text/", editing.edit_text, name="edit_text"),
    path("items/<uuid:item_id>/edit-word/", wopi.edit_word, name="edit_word"),
    path("wopi/files/<uuid:item_id>", wopi.wopi_file, name="wopi_file"),
    path("wopi/files/<uuid:item_id>/contents", wopi.wopi_contents, name="wopi_contents"),
]
