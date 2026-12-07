from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from profiles.views import signup

urlpatterns = [
    path("", include("planning.urls")),
    path("profile/", include("profiles.urls")),
    path("ai/", include("ai.urls")),
    path("study/", include("learning.urls")),
    path("accounts/login/", auth_views.LoginView.as_view(), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("accounts/signup/", signup, name="signup"),
    path("admin/", admin.site.urls),
]
