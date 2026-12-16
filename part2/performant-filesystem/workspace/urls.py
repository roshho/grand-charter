from django.urls import include, path

from . import archives, downloads, indexing_views, storage_metrics, views


urlpatterns = [
    path("", views.workspace, name="workspace"),
    path("api/folders/", views.folders),
    path("api/folders/<uuid:folder_id>/", views.folders),
    path("items/<uuid:item_id>/", views.detail, name="item-detail"),
    path("items/<uuid:item_id>/download/", downloads.file_download, name="file-download"),
    path("api/downloads/plan/", downloads.download_plan, name="download-plan"),
    path("api/downloads/zip/", downloads.download_zip, name="download-zip"),
    path("api/downloads/archives/", archives.create_archive, name="archive-create"),
    path("api/downloads/archives/<uuid:job_id>/", archives.archive_status, name="archive-status"),
    path("api/downloads/archives/<uuid:job_id>/file/", archives.archive_file, name="archive-file"),
    path("api/uploads/", views.upload_plan),
    path("api/uploads/<uuid:upload_id>/", views.upload_file),
    path("api/uploads/<uuid:upload_id>/multipart/", views.multipart_upload),
    path("indexing/", indexing_views.dashboard, name="indexing-dashboard"),
    path("api/indexing/", indexing_views.status_api, name="indexing-status"),
    path("api/storage/metrics/", storage_metrics.metrics_api, name="storage-metrics"),
    path("indexing/capacity/", indexing_views.set_capacity, name="indexing-capacity"),
    path("indexing/jobs/<int:job_id>/retry/", indexing_views.retry, name="indexing-retry"),
    path("permissions/<uuid:item_id>/", views.permissions, name="permissions"),
    path("api/items/<uuid:item_id>/permissions/", views.set_permission),
    path("api/items/<uuid:item_id>/rename/", views.rename_item),
    path("api/items/<uuid:item_id>/move/", views.move_item),
    path("api/items/<uuid:item_id>/delete/", views.delete_item),
    path("", include("workspace.editing_urls")),
    path("", include("workspace.sharing_urls")),
    path("", include("workspace.search_urls")),
]
