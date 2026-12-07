from decimal import Decimal
from types import SimpleNamespace

from django.test import TestCase, override_settings
from django.urls import reverse

from ai.engine import FakeEngine
from ai.errors import AIError, FailureKind, ValidationFailed
from planning import paths
from planning.models import GapAnalysis, LearningPath, PathProposal, Step
from planning.schemas import PathProposalSchema
from planning.tests.factories import gap_proposal, go_learner, path_proposal, step


class EstimateTests(TestCase):
    def test_totals_remaining_and_week_range(self):
        steps = [
            SimpleNamespace(effort_hours=Decimal("6"), is_done=True),
            SimpleNamespace(effort_hours=Decimal("10"), is_done=False),
            SimpleNamespace(effort_hours=Decimal("2"), is_done=False),
        ]
        e = paths.estimate(steps, Decimal("6"))
        self.assertEqual((e.total_hours, e.remaining_hours), (Decimal("18.0"), Decimal("12.0")))
        self.assertEqual((e.weeks_low, e.weeks_high), (2, 3))  # 12h / 6h = 2 weeks, widened
        self.assertEqual((e.done_steps, e.percent_effort), (1, 33))

    def test_nothing_remaining(self):
        e = paths.estimate([SimpleNamespace(effort_hours=Decimal("3"), is_done=True)], 5)
        self.assertEqual((e.weeks_low, e.weeks_high), (0, 0))


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class PathFlowTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.profile = go_learner()
        self.client.force_login(self.profile.user)
        FakeEngine.script(gap_proposal())
        self.client.post(reverse("gap_run", args=[self.profile.pk]), {"mode": "ai"})
        self.analysis = GapAnalysis.objects.get(is_current=True)

    def propose(self, proposal, reason=""):
        FakeEngine.script(proposal)
        return self.client.post(reverse("path_propose", args=[self.profile.pk]), {"mode": "ai", "reason": reason})

    def apply_latest(self):
        proposal = PathProposal.objects.latest("created_at")
        self.client.post(reverse("path_proposal_decide", args=[proposal.pk]), {"decision": "apply"})
        return LearningPath.objects.get(is_active=True)

    def problems(self, proposal):
        try:
            paths.validate_path_proposal(PathProposalSchema.model_validate(proposal), self.analysis)
        except ValidationFailed as exc:
            return exc.problems
        return []

    # validation ----------------------------------------------------------
    def test_validation_catches_structural_problems(self):
        bad = path_proposal([
            step("a", ["52"], ["c"]),                 # forward reference
            step("b", ["99"], hours=90),              # unknown skill, invalid effort
            step("c", ["52"], ["a"]),                 # cycle a <-> c
            step("c", ["52"], ["a"]),                 # duplicate key
        ])
        text = " | ".join(self.problems(bad))
        for expected in ("comes later", "not in the required skills", "outside", "cycle", "more than once"):
            self.assertIn(expected, text)

    def test_workshop_cannot_introduce_untaught_skills(self):
        workshop = step("build-service", ["x-go-concurrency"], ["go-basics"])
        workshop["kind"] = "workshop"
        proposal = path_proposal([step("go-basics", ["52"]), workshop, step("http", ["x-go-http-services"])])
        self.assertTrue(any("cannot introduce x-go-concurrency" in p for p in self.problems(proposal)))

    def test_validation_requires_core_gap_coverage(self):
        uncovered = path_proposal([step("a", ["52"]), step("b", ["52"], ["a"]), step("c", ["52"], ["b"])])
        self.assertTrue(any("x-go-concurrency" in p for p in self.problems(uncovered)))

    # generation and application --------------------------------------------
    def test_proposal_is_reviewed_before_it_becomes_the_plan(self):
        response = self.propose(path_proposal())
        proposal = PathProposal.objects.get()
        self.assertRedirects(response, reverse("path_proposal", args=[proposal.pk]))
        self.assertFalse(LearningPath.objects.exists())
        path = self.apply_latest()
        self.assertEqual((path.version, path.steps.count()), (1, 3))
        self.assertEqual(paths.next_step(path).key, "go-basics")

    def test_next_step_respects_prerequisites_and_progress(self):
        self.propose(path_proposal())
        path = self.apply_latest()
        basics = path.steps.get(key="go-basics")
        self.client.post(reverse("step_status", args=[basics.pk]), {"status": "done"})
        self.assertEqual(paths.next_step(path).key, "goroutines")

    def test_replan_keeps_progress_of_equivalent_steps_even_when_reordered(self):
        self.propose(path_proposal())
        v1 = self.apply_latest()
        for key in ("go-basics", "http-services"):
            paths.set_status(v1.steps.get(key=key), Step.Status.DONE)

        new = path_proposal([
            step("go-basics", ["52"], hours=6),
            step("http-services", ["x-go-http-services"], ["go-basics"], hours=4, title="HTTP in Go"),
            step("race-conditions", ["x-go-concurrency"], ["go-basics"], hours=3),
            step("goroutines", ["x-go-concurrency"], ["race-conditions"], hours=5),
        ])
        self.propose(new, reason="Struggled with races")
        proposal = PathProposal.objects.latest("created_at")
        self.assertEqual(proposal.diff["counts"]["progress_kept"], 2)
        v2 = self.apply_latest()
        self.assertEqual(v2.version, 2)
        self.assertTrue(v2.steps.get(key="http-services").is_done)
        self.assertEqual(v2.steps.get(key="http-services").carried_from.path, v1)
        self.assertEqual(v2.steps.get(key="race-conditions").status, Step.Status.TODO)
        self.assertFalse(LearningPath.objects.get(pk=v1.pk).is_active)
        self.assertTrue(v1.steps.get(key="go-basics").is_done)  # history intact

    def test_substantially_changed_step_is_not_silently_carried_over(self):
        self.propose(path_proposal())
        v1 = self.apply_latest()
        paths.set_status(v1.steps.get(key="go-basics"), Step.Status.DONE)
        changed = path_proposal()
        changed["modules"][0]["steps"][0]["objective"] = "Master generics and reflection"
        changed["modules"][0]["steps"][0]["same_meaning_as_current"] = False
        self.propose(changed)
        v2 = self.apply_latest()
        basics = v2.steps.get(key="go-basics")
        self.assertEqual(basics.status, Step.Status.TODO)
        self.assertTrue(basics.needs_recheck)

    def test_failed_replan_keeps_current_plan(self):
        self.propose(path_proposal())
        v1 = self.apply_latest()
        FakeEngine.script(AIError(FailureKind.TIMEOUT), AIError(FailureKind.TIMEOUT))
        response = self.client.post(reverse("path_propose", args=[self.profile.pk]), {"mode": "ai"}, follow=True)
        self.assertContains(response, "Your current plan was kept")
        self.assertContains(response, "Propose fallback plan")
        self.assertEqual(LearningPath.objects.get(is_active=True), v1)
        self.assertEqual(PathProposal.objects.count(), 1)

    def test_invalid_plan_twice_stores_no_proposal(self):
        bad = path_proposal([step("a", ["52"])])
        FakeEngine.script(bad, bad)
        self.client.post(reverse("path_propose", args=[self.profile.pk]), {"mode": "ai"})
        self.assertFalse(PathProposal.objects.exists())

    def test_stale_proposal_cannot_be_applied(self):
        self.propose(path_proposal())
        first = PathProposal.objects.get()
        self.propose(path_proposal())  # discards the first open proposal
        first.refresh_from_db()
        self.client.post(reverse("path_proposal_decide", args=[first.pk]), {"decision": "apply"})
        self.assertFalse(LearningPath.objects.exists())

    def test_weekly_hours_change_updates_estimate_without_new_version(self):
        self.propose(path_proposal())
        self.apply_latest()
        self.client.post(reverse("path_weekly_hours", args=[self.profile.pk]), {"weekly_hours": "3"})
        response = self.client.get(reverse("learning_path", args=[self.profile.pk]))
        self.assertEqual(LearningPath.objects.count(), 1)
        self.assertEqual(response.context["estimate"].weekly_hours, Decimal("3.0"))
        self.assertEqual(response.context["estimate"].weeks_low, 5)  # 15h / 3h = 5 weeks

    def test_graph_fallback_plan_orders_prerequisites(self):
        self.client.post(reverse("path_propose", args=[self.profile.pk]), {"mode": "graph"})
        path = self.apply_latest()
        self.assertTrue(path.is_fallback)
        keys = list(path.steps.values_list("key", flat=True))
        self.assertLess(keys.index("learn-golang"), keys.index("learn-go-concurrency"))

    def test_other_users_cannot_touch_my_steps(self):
        self.propose(path_proposal())
        step_obj = self.apply_latest().steps.first()
        self.client.force_login(go_learner("bo").user)
        self.assertEqual(self.client.post(reverse("step_status", args=[step_obj.pk]), {"status": "done"}).status_code, 404)


class DashboardTests(TestCase):
    def test_next_action_follows_the_journey(self):
        profile = go_learner()
        self.client.force_login(profile.user)
        self.assertContains(self.client.get(reverse("dashboard")), "Run the gap analysis")
        self.client.post(reverse("gap_run", args=[profile.pk]), {"mode": "graph"})
        self.assertContains(self.client.get(reverse("dashboard")), "Build the learning path")
        self.client.post(reverse("path_propose", args=[profile.pk]), {"mode": "graph"})
        self.assertContains(self.client.get(reverse("dashboard")), "Review the plan proposal")
