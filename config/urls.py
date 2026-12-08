from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from career.urls import goal_patterns as career_goal_patterns
from curriculum.urls import goal_patterns as curriculum_goal_patterns
from learning.urls import goal_patterns as learning_goal_patterns
from planning.urls import goal_patterns as planning_goal_patterns
from profiles.urls import goal_list_patterns
from profiles.urls import goal_patterns as profile_goal_patterns
from profiles.views import signup

urlpatterns = [
    path("", include("planning.urls")),
    path("profile/", include("profiles.urls")),
    path("goals/", include(goal_list_patterns)),
    path(
        "goals/<int:goal_id>/",
        include(profile_goal_patterns + planning_goal_patterns + learning_goal_patterns + career_goal_patterns
                + curriculum_goal_patterns),
    ),
    path("ai/", include("ai.urls")),
    path("career/", include("career.urls")),
    path("curriculum/", include("curriculum.urls")),
    path("study/", include("learning.urls")),
    path("accounts/login/", auth_views.LoginView.as_view(), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("accounts/signup/", signup, name="signup"),
    path("admin/", admin.site.urls),
]
