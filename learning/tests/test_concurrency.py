"""Slow generations run once: duplicate submits are refused, never doubled."""

from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from ai.engine import FakeEngine
from ai.locks import AlreadyRunning, single_flight
from ai.models import InFlight
from learning.models import Adaptation, Exercise, Lesson
from learning.tests.helpers import (
    assessment,
    exercise_set,
    learner_with_path,
    lesson_payload,
)
from profiles.models import Interview


class SingleFlightTests(TestCase):
    def test_second_run_is_refused_and_the_key_is_released(self):
        with single_flight("lesson:1", "Writing"):
            with self.assertRaises(AlreadyRunning):
                with single_flight("lesson:1", "Writing"):
                    pass
        self.assertFalse(InFlight.objects.exists())

    def test_abandoned_run_does_not_block_forever(self):
        InFlight.objects.create(key="lesson:1", label="Writing")
        InFlight.objects.update(started_at=timezone.now() - timedelta(hours=1))
        with single_flight("lesson:1", "Writing"):
            pass

    def test_guard_of_a_crashed_process_is_recovered_at_once(self):
        import subprocess
        import sys

        dead = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
        InFlight.objects.create(key="lesson:1", label="Writing", pid=int(dead.stdout))  # fresh, but its process is gone
        with single_flight("lesson:1", "Writing"):
            pass
        self.assertFalse(InFlight.objects.exists())

    def test_guard_of_a_live_process_still_blocks(self):
        import os

        InFlight.objects.create(key="lesson:1", label="Writing", pid=os.getppid())
        with self.assertRaises(AlreadyRunning):
            with single_flight("lesson:1", "Writing"):
                pass


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class DuplicateRequestTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.goal, self.path = learner_with_path(self)
        self.step = self.path.steps.get(key="goroutines")

    def test_lesson_requested_while_one_is_running_is_not_generated_twice(self):
        InFlight.objects.create(key=f"lesson:{self.step.pk}", label="Writing this masterclass")
        calls = len(FakeEngine.calls)
        response = self.client.post(reverse("lesson_generate", args=[self.step.pk]), follow=True)
        self.assertContains(response, "already running")
        self.assertContains(response, "is in progress")  # banner on the page
        self.assertEqual(len(FakeEngine.calls), calls)
        self.assertFalse(Lesson.objects.exists())

    def test_failed_regeneration_keeps_the_previous_lesson(self):
        FakeEngine.script(lesson_payload())
        self.client.post(reverse("lesson_generate", args=[self.step.pk]))
        from ai.errors import AIError, FailureKind

        FakeEngine.script(AIError(FailureKind.TIMEOUT), AIError(FailureKind.TIMEOUT))
        response = self.client.post(reverse("lesson_generate", args=[self.step.pk]), {"focus": "x"}, follow=True)
        self.assertContains(response, "The previous version is still here")
        self.assertTrue(Lesson.objects.get().is_current)
        self.assertFalse(InFlight.objects.exists())  # released after failure

    def test_adaptation_cannot_be_accepted_twice(self):
        FakeEngine.script(exercise_set())
        self.client.post(reverse("practice_generate", args=[self.step.pk]))
        FakeEngine.script(assessment("partial", action="extra_exercise"))
        self.client.post(reverse("exercise_answer", args=[Exercise.objects.first().pk]), {"answer": "a"})
        adaptation = Adaptation.objects.get()
        FakeEngine.script(exercise_set(1))
        self.client.post(reverse("adaptation_decide", args=[adaptation.pk]), {"decision": "accept"})
        response = self.client.post(reverse("adaptation_decide", args=[adaptation.pk]), {"decision": "accept"}, follow=True)
        self.assertContains(response, "already decided")
        self.assertEqual(Exercise.objects.count(), 4)

    def test_repeated_interview_answer_is_ignored_without_error(self):
        Interview.objects.create(goal=self.goal, turns=[
            {"role": "interviewer", "text": "Scope?", "why": "", "suggestions": []},
            {"role": "learner", "text": "APIs", "skipped": False},
        ], status=Interview.Status.ACTIVE)
        response = self.client.post(
            reverse("profile_interview_action", args=[self.goal.pk]), {"action": "answer", "answer": "APIs"}, follow=True
        )
        self.assertContains(response, "already answered")
