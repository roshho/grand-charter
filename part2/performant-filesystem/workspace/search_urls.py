from django.urls import path

from .search import search_api, search_page

urlpatterns = [
    path("search/", search_page, name="workspace_search"),
    path("api/search/", search_api, name="workspace_search_api"),
]
