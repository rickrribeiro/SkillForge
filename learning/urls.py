from django.urls import path

from learning import views

urlpatterns = [
    path("steps/<int:pk>/", views.study, name="study"),
    path("steps/<int:pk>/lesson/", views.lesson_generate, name="lesson_generate"),
    path("steps/<int:pk>/explain/", views.explanation_generate, name="explanation_generate"),
    path("steps/<int:pk>/practice/", views.practice_page, name="practice"),
    path("steps/<int:pk>/tutor/", views.tutor_page, name="tutor"),
    path("steps/<int:pk>/review/", views.review_center, name="review_center"),
    path("steps/<int:pk>/review/run/", views.review_run, name="review_run"),
    path("steps/<int:pk>/review/decide/", views.review_decide, name="review_decide"),
    path("steps/<int:pk>/review/undo/", views.review_undo, name="review_undo"),
    path("steps/<int:pk>/cards/generate/", views.cards_generate, name="cards_generate"),
    path("steps/<int:pk>/cards/add/", views.card_add, name="card_add"),
    path("cards/<int:pk>/review/", views.card_review, name="card_review"),
    path("cards/<int:pk>/delete/", views.card_delete, name="card_delete"),
    path("steps/<int:pk>/tutor/ask/", views.tutor_ask, name="tutor_ask"),
    path("steps/<int:pk>/practice/generate/", views.practice_generate, name="practice_generate"),
    path("exercises/<int:pk>/answer/", views.exercise_answer, name="exercise_answer"),
    path("exercises/<int:pk>/reveal/", views.exercise_reveal, name="exercise_reveal"),
    path("adaptations/<int:pk>/decide/", views.adaptation_decide, name="adaptation_decide"),
]
# Mounted at /goals/<goal_id>/.
goal_patterns = [
    path("state/", views.learning_state, name="learning_state"),
    path("map/", views.knowledge_map, name="knowledge_map"),
    path("cards/", views.flashcards, name="flashcards"),
]
