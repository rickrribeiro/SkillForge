from django.urls import path

from ai import views

urlpatterns = [path("settings/", views.settings_view, name="ai_settings")]
