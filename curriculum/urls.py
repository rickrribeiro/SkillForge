from django.urls import path

from curriculum import views

# Mounted at /curriculum/.
urlpatterns = [
    path("maps/<int:pk>/", views.map_detail, name="curriculum_map"),
    path("maps/<int:pk>/action/", views.map_action, name="curriculum_map_action"),
]

# Mounted at /goals/<goal_id>/.
goal_patterns = [
    path("planning/", views.curriculum_home, name="curriculum_home"),
    path("planning/diagnostic/", views.diagnostic_view, name="curriculum_diagnostic"),
]
