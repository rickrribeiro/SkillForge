from django.urls import path

from career import views

# Mounted at /career/.
urlpatterns = [
    path("jobs/new/", views.job_new, name="career_job_new"),
    path("jobs/<int:pk>/", views.job_detail, name="career_job"),
    path("jobs/<int:pk>/action/", views.job_action, name="career_job_action"),
    path("interviews/<int:pk>/", views.interview_detail, name="career_interview"),
    path("interviews/<int:pk>/action/", views.interview_action, name="career_interview_action"),
]

# Mounted at /goals/<goal_id>/.
goal_patterns = [
    path("career/", views.career_home, name="career_home"),
    path("career/interviews/", views.interview_list, name="career_interviews"),
    path("career/interviews/new/", views.interview_new, name="career_interview_new"),
]
