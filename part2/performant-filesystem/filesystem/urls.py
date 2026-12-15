from django.contrib.auth import views as auth
from django.http import HttpResponse
from django.urls import include, path

from workspace import views

urlpatterns = [
    path("", views.workspace, name="workspace"),
    path("health/", lambda request: HttpResponse("ok")),
    path("login/", auth.LoginView.as_view(template_name="workspace/login.html"), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("api/folders/", views.folders),
    path("api/folders/<uuid:folder_id>/", views.folders),
    path("items/<uuid:item_id>/", views.detail, name="item-detail"),
    path("items/<uuid:item_id>/download/", views.file_download, name="file-download"),
    path("api/uploads/", views.upload_plan),
    path("api/uploads/<uuid:upload_id>/", views.upload_file),
    path("permissions/<uuid:item_id>/", views.permissions, name="permissions"),
    path("api/items/<uuid:item_id>/permissions/", views.set_permission),
    path("api/items/<uuid:item_id>/rename/", views.rename_item),
    path("api/items/<uuid:item_id>/move/", views.move_item),
    path("api/items/<uuid:item_id>/delete/", views.delete_item),
    path("", include("workspace.editing_urls")),
    path("", include("workspace.sharing_urls")),
    path("", include("workspace.search_urls")),
]
