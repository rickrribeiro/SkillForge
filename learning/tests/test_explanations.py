"""Explain differently adds a focused complement; it never replaces the lesson or proves mastery."""

from django.test import TestCase, override_settings
from django.urls import reverse

from ai.engine import FakeEngine
from ai.errors import AIError, FailureKind
from learning import state
from learning.models import Adaptation, Exercise, Explanation, Lesson
from learning.tests.helpers import (
    assessment,
    exercise_set,
    learner_with_path,
    lesson_payload,
)


def explanation_payload(title="Signal versus receipt"):
    body = "A different way in: a timeline. " * 30
    return {"title": title, "content_markdown": body + "\n\n> [!ANSWER] The client stops first."}


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class ExplanationTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.goal, self.path = learner_with_path(self)
        self.step = self.path.steps.get(key="goroutines")
        FakeEngine.script(lesson_payload())
        self.client.post(reverse("lesson_generate", args=[self.step.pk]))
        self.lesson = Lesson.objects.get()

    def ask(self, text="Why do unbuffered sends block?"):
        return self.client.post(reverse("explanation_generate", args=[self.step.pk]), {"request": text})

    def test_explanation_is_added_next_to_the_unchanged_lesson(self):
        FakeEngine.script(explanation_payload())
        self.ask()
        explanation = Explanation.objects.get()
        self.assertEqual((explanation.lesson, explanation.source), (self.lesson, "learner"))
        self.assertEqual(Lesson.objects.count(), 1)
        self.assertTrue(Lesson.objects.get().is_current)
        sent = FakeEngine.calls[-1]["input"]
        self.assertIn(self.lesson.content_markdown[:200], sent)  # the original lesson is the context
        self.assertIn("<<<\nWhy do unbuffered sends block?\n>>>", sent)  # the request is delimited data
        page = self.client.get(reverse("study", args=[self.step.pk]))
        self.assertContains(page, "Signal versus receipt")
        self.assertContains(page, "Rewrite the whole masterclass")

    def test_failure_stores_nothing_and_keeps_the_question(self):
        FakeEngine.script(AIError(FailureKind.UNAVAILABLE), AIError(FailureKind.UNAVAILABLE))
        self.ask("my question")
        self.assertFalse(Explanation.objects.exists())
        self.assertContains(self.client.get(reverse("study", args=[self.step.pk])), "my question")

    def test_accepted_adaptation_adds_an_explanation_but_no_evidence(self):
        FakeEngine.script(exercise_set())
        self.client.post(reverse("practice_generate", args=[self.step.pk]))
        exercise = Exercise.objects.first()
        FakeEngine.script(assessment("partial", action="alternative_explanation"))
        self.client.post(reverse("exercise_answer", args=[exercise.pk]), {"answer": "sends never block"})
        adaptation = Adaptation.objects.get()
        FakeEngine.script(explanation_payload())
        self.client.post(reverse("adaptation_decide", args=[adaptation.pk]), {"decision": "accept"})

        explanation = Explanation.objects.get()
        self.assertEqual(explanation.source, "adaptation")
        self.assertIn("Thinks sends never block", FakeEngine.calls[-1]["input"])
        self.assertEqual(Lesson.objects.count(), 1)  # no full regeneration
        skill = next(s for s in state.compute(self.path.analysis, self.path) if s.skill.name == "Go concurrency")
        self.assertNotIn("understanding", skill.evidence)
        self.assertTrue(skill.difficulties)
        rec = state.recommendation(state.compute(self.path.analysis, self.path), self.path)
        self.assertEqual(rec["where"], "practice")
        self.assertContains(self.client.get(reverse("study", args=[self.step.pk])), "Answer again")
