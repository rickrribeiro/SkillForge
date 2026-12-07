from django.urls import path

from ai import views

urlpatterns = [
    path("settings/", views.settings_view, name="ai_settings"),
    path("openai/connect/", views.openai_connect, name="openai_connect"),
    path("openai/callback/", views.openai_callback, name="openai_callback"),
    path("openai/disconnect/", views.openai_disconnect, name="openai_disconnect"),
]
