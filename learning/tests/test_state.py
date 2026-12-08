from django.test import TestCase, override_settings
from django.urls import reverse

from ai.engine import FakeEngine
from learning import state
from learning.models import Adaptation, Exercise
from learning.tests.helpers import (
    assessment,
    exercise_set,
    learner_with_path,
    lesson_payload,
)
from planning import paths
from planning.models import Step


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class LearningStateTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.profile, self.path = learner_with_path(self)
        self.step = self.path.steps.get(key="goroutines")
        self.analysis = self.path.analysis

    def skill_state(self, name="Go concurrency"):
        states = state.compute(self.analysis, self.path)
        return next(s for s in states if s.skill.name == name)

    def answer(self, exercise, verdict):
        FakeEngine.script(assessment(verdict))
        self.client.post(reverse("exercise_answer", args=[exercise.pk]), {"answer": "text"})

    def test_completion_and_reading_never_count_as_demonstration(self):
        FakeEngine.script(lesson_payload())
        self.client.post(reverse("lesson_generate", args=[self.step.pk]))
        paths.set_status(Step.objects.get(pk=self.step.pk), Step.Status.DONE)
        s = self.skill_state()
        self.assertEqual(s.stage, "completed")
        self.assertNotIn("understanding", s.evidence)
        rec = state.recommendation(state.compute(self.analysis, self.path), self.path)
        self.assertIn("no answer shows understanding", rec["why"])

    def test_only_unaided_correct_application_shows_autonomy(self):
        FakeEngine.script(exercise_set())
        self.client.post(reverse("practice_generate", args=[self.step.pk]))
        conceptual, code_reading, _ = Exercise.objects.order_by("order")
        self.answer(conceptual, "correct")
        self.assertEqual(self.skill_state().stage, "understanding")
        self.client.post(reverse("exercise_reveal", args=[code_reading.pk]), {"what": "hint"})
        self.answer(code_reading, "correct")
        s = self.skill_state()
        self.assertEqual(s.stage, "application")
        self.assertTrue(s.supported)
        self.answer(Exercise.objects.order_by("order")[2], "correct")
        self.assertEqual(self.skill_state().stage, "autonomy")

    def test_difficulties_are_listed_with_their_source(self):
        FakeEngine.script(exercise_set())
        self.client.post(reverse("practice_generate", args=[self.step.pk]))
        self.answer(Exercise.objects.first(), "gap")
        self.assertTrue(any("Thinks sends never block" in d for d in self.skill_state().difficulties))
        self.assertContains(self.client.get(reverse("learning_state", args=[self.profile.pk])), "Thinks sends never block")

    def test_a_later_correct_answer_resolves_the_difficulty(self):
        FakeEngine.script(exercise_set())
        self.client.post(reverse("practice_generate", args=[self.step.pk]))
        exercise = Exercise.objects.first()
        self.answer(exercise, "partial")
        Adaptation.objects.update(status=Adaptation.Status.ACCEPTED)
        rec = state.recommendation(state.compute(self.analysis, self.path), self.path)
        self.assertEqual((rec["step"], rec["where"]), (self.step, "practice"))
        self.assertIn("answer it again", rec["why"])
        self.answer(exercise, "correct")
        s = self.skill_state()
        self.assertEqual((s.difficulties, s.unresolved), ([], []))

    def test_map_contains_only_the_goal_subgraph(self):
        response = self.client.get(reverse("knowledge_map", args=[self.profile.pk]))
        names = {n["name"] for n in response.context["graph"]["nodes"]}
        self.assertIn("Go concurrency", names)
        self.assertIn("Node.js", names)  # transfer source
        self.assertNotIn("Laravel", names)
        kinds = {e["kind"] for e in response.context["graph"]["edges"]}
        self.assertEqual(kinds, {"transfer", "prerequisite"})
