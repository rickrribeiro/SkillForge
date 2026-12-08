"""The tutor is grounded in the step and never sees hidden reference answers."""

from django.test import TestCase, override_settings
from django.urls import reverse

from ai.engine import FakeEngine
from ai.errors import AIError, FailureKind
from learning import state
from learning.models import Exercise, TutorMessage
from learning.tests.helpers import (
    assessment,
    exercise_set,
    learner_with_path,
    lesson_payload,
)


def reply(text="Because the send waits for a receiver.", suggestion="practice"):
    return {"answer_markdown": text, "suggestion": suggestion}


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class TutorTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.goal, self.path = learner_with_path(self)
        self.step = self.path.steps.get(key="goroutines")
        FakeEngine.script(lesson_payload(), exercise_set())
        self.client.post(reverse("lesson_generate", args=[self.step.pk]))
        self.client.post(reverse("practice_generate", args=[self.step.pk]))
        FakeEngine.script(assessment("partial"))
        self.client.post(reverse("exercise_answer", args=[Exercise.objects.first().pk]), {"answer": "never blocks"})

    def ask(self, text="Why does the send block?"):
        return self.client.post(reverse("tutor_ask", args=[self.step.pk]), {"question": text}, follow=True)

    def test_reply_is_grounded_and_hides_reference_answers(self):
        FakeEngine.script(reply())
        response = self.ask()
        sent = FakeEngine.calls[-1]["input"]
        self.assertIn("How do goroutines run concurrently?", sent)  # lesson context
        self.assertIn("Thinks sends never block", sent)  # the learner's observed misconception
        self.assertNotIn("SECRET-REFERENCE", sent)
        self.assertIn("<<<\nWhy does the send block?\n>>>", sent)
        self.assertContains(response, "Because the send waits for a receiver.")
        self.assertContains(response, "Go to practice")
        self.assertEqual(TutorMessage.objects.count(), 2)

    def test_history_is_carried_and_failures_keep_the_question(self):
        FakeEngine.script(reply("First answer."))
        self.ask("first")
        FakeEngine.script(AIError(FailureKind.UNAVAILABLE), AIError(FailureKind.UNAVAILABLE))
        response = self.ask("second question")
        self.assertEqual(TutorMessage.objects.count(), 2)
        self.assertContains(response, "second question")  # kept in the box
        FakeEngine.script(reply())
        self.ask("third")
        self.assertIn("Tutor: First answer.", FakeEngine.calls[-1]["input"])

    def test_conversation_is_not_evidence(self):
        before = [s.evidence for s in state.compute(self.path.analysis, self.path)]
        FakeEngine.script(reply())
        self.ask()
        self.assertEqual(before, [s.evidence for s in state.compute(self.path.analysis, self.path)])

    def test_other_users_cannot_use_my_tutor(self):
        from planning.tests.factories import go_learner

        other = go_learner("bo")
        self.client.force_login(other.user)
        self.assertEqual(self.ask().status_code, 404)
