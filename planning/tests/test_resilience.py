"""The outage switch, end to end through the views: the call is attempted and fails, nothing valid is
replaced, the learner keeps working, a labelled fallback is offered, and turning it off recovers."""

from django.test import TestCase, override_settings
from django.urls import reverse

from ai.engine import FakeEngine
from ai.models import AIRun, AISettings
from learning.tests.helpers import learner_with_path
from planning.models import GapAnalysis, LearningPath, PathProposal, Step
from planning.tests.factories import gap_proposal


def outage(on: bool) -> None:
    s = AISettings.load()
    s.simulate_outage = on
    s.save()


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class OutageAndRecoveryTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.goal, self.path = learner_with_path(self)
        self.done = self.path.steps.order_by("order").first()
        self.done.status = Step.Status.DONE
        self.done.save()

    def test_outage_fails_the_call_keeps_everything_offers_fallback_and_recovers(self):
        analysis = GapAnalysis.objects.get(goal=self.goal, is_current=True)
        outage(True)
        page = self.client.get(reverse("learning_path", args=[self.goal.pk]))
        self.assertContains(page, "AI unavailable — simulated outage")
        self.assertContains(page, self.done.title)  # the valid plan stays readable

        response = self.client.post(reverse("gap_run", args=[self.goal.pk]), {"mode": "ai"}, follow=True)
        self.assertContains(response, "outage switch is on")  # the failure is named
        self.assertContains(response, "Use skill-graph fallback")
        self.assertEqual(GapAnalysis.objects.get(goal=self.goal, is_current=True), analysis)
        self.assertEqual(AIRun.objects.filter(failure_kind="simulated_outage").count(), 1)
        calls = len(FakeEngine.calls)

        self.client.post(reverse("path_propose", args=[self.goal.pk]), {"mode": "ai", "reason": "more practice"})
        self.assertEqual(len(FakeEngine.calls), calls)
        self.assertFalse(PathProposal.objects.filter(goal=self.goal, applied_at__isnull=True, discarded_at__isnull=True).exists())
        active = LearningPath.objects.get(goal=self.goal, is_active=True)
        self.assertEqual(active, self.path)
        self.assertEqual(active.steps.get(pk=self.done.pk).status, "done")  # progress untouched

        outage(False)  # recovery: the same action now works
        FakeEngine.script(gap_proposal())
        self.client.post(reverse("gap_run", args=[self.goal.pk]), {"mode": "ai"})
        self.assertNotEqual(GapAnalysis.objects.get(goal=self.goal, is_current=True), analysis)
        self.assertNotContains(self.client.get(reverse("dashboard")), "AI unavailable")
