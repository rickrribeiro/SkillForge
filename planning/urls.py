from django.urls import path

from planning import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("gaps/", views.gap_analysis, name="gap_analysis"),
    path("path/", views.learning_path, name="learning_path"),
]
