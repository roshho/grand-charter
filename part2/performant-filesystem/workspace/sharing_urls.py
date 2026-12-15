from django.urls import path

from . import sharing


urlpatterns = [
    path("api/downloads/plan/", sharing.download_plan, name="download-plan"),
    path("api/downloads/zip/", sharing.download_zip, name="download-zip"),
    path("sharing/<uuid:item_id>/", sharing.guest_admin, name="guest-admin"),
    path("g/<str:token>/", sharing.guest_page, name="guest-home"),
    path("g/<str:token>/items/<uuid:item_id>/", sharing.guest_page, name="guest-item"),
    path("g/<str:token>/files/<uuid:item_id>/preview/", sharing.guest_file_preview, name="guest-file-preview"),
    path("g/<str:token>/files/<uuid:item_id>/download/", sharing.guest_file_download, name="guest-file-download"),
    path("g/<str:token>/downloads/plan/", sharing.guest_download_plan, name="guest-download-plan"),
    path("g/<str:token>/downloads/zip/", sharing.guest_download_zip, name="guest-download-zip"),
]
