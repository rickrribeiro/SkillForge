from django.urls import path

from planning import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("gaps/", views.gap_analysis, name="gap_analysis"),
    path("gaps/run/", views.gap_run, name="gap_run"),
    path("gaps/add/", views.gap_skill_add, name="gap_skill_add"),
    path("gaps/confirm/", views.gap_confirm, name="gap_confirm"),
    path("gaps/skills/<int:pk>/status/", views.gap_skill_status, name="gap_skill_status"),
    path("gaps/skills/<int:pk>/remove/", views.gap_skill_remove, name="gap_skill_remove"),
    path("path/", views.learning_path, name="learning_path"),
]
