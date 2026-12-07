from django.urls import path

from profiles import views

urlpatterns = [
    path("", views.profile_edit, name="profile"),
    path("skills/add/", views.skill_add, name="profile_skill_add"),
    path("skills/<int:pk>/update/", views.skill_update, name="profile_skill_update"),
    path("skills/<int:pk>/remove/", views.skill_remove, name="profile_skill_remove"),
]

# Mounted at /goals/.
goal_list_patterns = [
    path("", views.my_learning, name="my_learning"),
    path("new/", views.goal_create, name="goal_create"),
    path("switch/", views.goal_switch, name="goal_switch"),
]

# Mounted at /goals/<goal_id>/.
goal_patterns = [
    path("", views.goal_overview, name="goal_overview"),
    path("rename/", views.goal_rename, name="goal_rename"),
    path("status/", views.goal_status, name="goal_status"),
    path("interview/", views.interview_page, name="profile_interview"),
    path("interview/action/", views.interview_action, name="profile_interview_action"),
]
