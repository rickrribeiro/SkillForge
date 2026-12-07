from django.urls import path

from learning import views

urlpatterns = [
    path("steps/<int:pk>/", views.study, name="study"),
    path("steps/<int:pk>/lesson/", views.lesson_generate, name="lesson_generate"),
]
