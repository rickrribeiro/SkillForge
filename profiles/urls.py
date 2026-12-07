from django.urls import path

from profiles import views

urlpatterns = [
    path("", views.profile_edit, name="profile"),
    path("skills/add/", views.skill_add, name="profile_skill_add"),
    path("skills/<int:pk>/update/", views.skill_update, name="profile_skill_update"),
    path("skills/<int:pk>/remove/", views.skill_remove, name="profile_skill_remove"),
]
urlpatterns += [
    path("interview/", views.interview_page, name="profile_interview"),
    path("interview/action/", views.interview_action, name="profile_interview_action"),
]
