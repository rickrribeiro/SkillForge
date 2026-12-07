"""Learning goals are independent journeys: isolation, ownership and status."""

from django.test import TestCase, override_settings
from django.urls import reverse

from ai.engine import FakeEngine
from learning.models import Exercise
from learning.tests.helpers import assessment, exercise_set, learner_with_path
from planning.models import GapAnalysis, LearningPath
from planning.tests.factories import add_goal, gap_proposal, go_learner
from profiles.models import LearningGoal


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class GoalIsolationTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.go, self.path = learner_with_path(self)
        self.rust = add_goal(self.go.profile, name="Rust", goal="Write systems tools in Rust", target=52)

    def test_work_on_one_goal_leaves_the_other_untouched(self):
        FakeEngine.script(gap_proposal(goal_interpretation="Rust tools."))
        self.client.post(reverse("gap_run", args=[self.rust.pk]), {"mode": "ai"})
        self.assertEqual(self.rust.analyses.count(), 1)
        self.assertEqual(self.go.analyses.get(is_current=True).goal_interpretation, "Ship production Go HTTP services.")
        self.assertTrue(LearningPath.objects.get(pk=self.path.pk).is_active)
        self.assertFalse(self.rust.paths.exists())
        # Editing one goal's text does not touch the other.
        self.client.post(reverse("goal_overview", args=[self.rust.pk]), {
            "name": "Rust CLI", "goal_type": "new_stack", "goal": "Rust command-line tools", "weekly_hours": "3",
        })
        self.go.refresh_from_db()
        self.assertEqual((self.go.name, self.go.weekly_hours), ("Go", 6))

    def test_evidence_stays_in_its_goal(self):
        step = self.path.steps.get(key="goroutines")
        FakeEngine.script(exercise_set())
        self.client.post(reverse("practice_generate", args=[step.pk]))
        FakeEngine.script(assessment("correct", action="none"))
        self.client.post(reverse("exercise_answer", args=[Exercise.objects.first().pk]), {"answer": "x"})
        self.client.get(reverse("learning_state", args=[self.go.pk]))
        response = self.client.get(reverse("learning_state", args=[self.rust.pk]))
        self.assertContains(response, "Run the gap analysis")
        self.assertNotContains(response, "Go concurrency")

    def test_another_users_goal_and_its_objects_are_not_reachable(self):
        other = go_learner("bo")
        self.assertEqual(self.client.get(reverse("gap_analysis", args=[other.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("gap_run", args=[other.pk]), {"mode": "graph"}).status_code, 404)
        self.assertEqual(self.client.post(reverse("goal_status", args=[other.pk]), {"action": "archive"}).status_code, 404)
        self.assertEqual(self.client.post(reverse("goal_switch"), {"goal": other.pk}).status_code, 404)
        self.assertFalse(GapAnalysis.objects.filter(goal=other).exists())
        self.client.force_login(other.user)
        step = self.path.steps.first()
        self.assertEqual(self.client.get(reverse("study", args=[step.pk])).status_code, 404)

    def test_visiting_a_goal_makes_it_active_and_archiving_clears_it(self):
        self.client.get(reverse("goal_overview", args=[self.go.pk]))
        self.assertEqual(self.go.profile.__class__.objects.get(pk=self.go.profile_id).active_goal, self.go)
        self.client.post(reverse("goal_status", args=[self.go.pk]), {"action": "archive"})
        self.go.refresh_from_db()
        self.assertEqual(self.go.status, LearningGoal.Status.ARCHIVED)
        self.assertContains(self.client.get(reverse("dashboard")), "Rust")
        self.client.post(reverse("goal_status", args=[self.go.pk]), {"action": "restore"})
        self.go.refresh_from_db()
        self.assertEqual(self.go.status, LearningGoal.Status.IN_PROGRESS)  # it still has an active plan

    def test_profile_change_offers_but_does_not_run_a_new_analysis(self):
        self.client.post(reverse("profile_skill_add"), {"name": "Rust", "level": 1})
        response = self.client.get(reverse("gap_analysis", args=[self.go.pk]))
        self.assertContains(response, "developer profile changed since this analysis")
        self.assertEqual(self.go.analyses.count(), 1)
