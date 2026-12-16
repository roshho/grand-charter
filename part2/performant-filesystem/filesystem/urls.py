from django.contrib.auth import views as auth
from django.http import HttpResponse
from django.urls import include, path

urlpatterns = [
    path("health/", lambda request: HttpResponse("ok")),
    path("login/", auth.LoginView.as_view(template_name="workspace/login.html"), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("", include("workspace.urls")),
]
