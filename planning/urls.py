from django.urls import path

from planning import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("gaps/skills/<int:pk>/status/", views.gap_skill_status, name="gap_skill_status"),
    path("gaps/skills/<int:pk>/remove/", views.gap_skill_remove, name="gap_skill_remove"),
    path("path/proposals/<int:pk>/", views.path_proposal, name="path_proposal"),
    path("path/proposals/<int:pk>/decide/", views.path_proposal_decide, name="path_proposal_decide"),
    path("path/steps/<int:pk>/status/", views.step_status, name="step_status"),
    path("path/steps/<int:pk>/notes/", views.step_note, name="step_note"),
]

# Mounted at /goals/<goal_id>/.
goal_patterns = [
    path("gaps/", views.gap_analysis, name="gap_analysis"),
    path("gaps/run/", views.gap_run, name="gap_run"),
    path("gaps/add/", views.gap_skill_add, name="gap_skill_add"),
    path("gaps/confirm/", views.gap_confirm, name="gap_confirm"),
    path("path/", views.learning_path, name="learning_path"),
    path("path/propose/", views.path_propose, name="path_propose"),
    path("path/hours/", views.weekly_hours, name="path_weekly_hours"),
]
