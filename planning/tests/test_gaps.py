from django.test import TestCase, override_settings
from django.urls import reverse

from ai.engine import FakeEngine
from ai.errors import AIError, FailureKind, ValidationFailed
from planning import gaps
from planning.models import GapAnalysis, RequiredSkill, Source
from planning.schemas import GapProposal
from planning.tests.factories import gap_proposal, go_learner


class GapValidationTests(TestCase):
    def setUp(self):
        self.profile = go_learner()

    def problems(self, proposal: dict) -> list[str]:
        try:
            gaps.validate_gap_proposal(GapProposal.model_validate(proposal), self.profile)
        except ValidationFailed as exc:
            return exc.problems
        return []

    def test_valid_proposal_passes(self):
        self.assertEqual(self.problems(gap_proposal()), [])

    def test_adjacent_experience_cannot_be_marked_known(self):
        proposal = gap_proposal()
        proposal["skills"][0]["status"] = "known"  # Golang was never declared
        self.assertTrue(any("not mastery" in p for p in self.problems(proposal)))

    def test_unknown_refs_and_foreign_transfers_are_rejected(self):
        proposal = gap_proposal()
        proposal["skills"][0]["ref"] = "99999"
        proposal["skills"][3]["transfers_from"] = ["52"]
        problems = self.problems(proposal)
        self.assertTrue(any("not an official skill ref" in p for p in problems))
        self.assertTrue(any("not one of the learner's declared skills" in p for p in problems))

    def test_cycles_and_duplicates_are_rejected(self):
        proposal = gap_proposal()
        proposal["skills"][0]["prerequisites"] = ["new:go-concurrency"]
        proposal["skills"].append(dict(proposal["skills"][2]))
        problems = self.problems(proposal)
        self.assertTrue(any("cycle" in p for p in problems))
        self.assertTrue(any("more than once" in p for p in problems))


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class GapAnalysisFlowTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.profile = go_learner()
        self.client.force_login(self.profile.user)

    def test_ai_analysis_is_persisted_with_extended_skills_and_prerequisites(self):
        FakeEngine.script(gap_proposal())
        self.client.post(reverse("gap_run", args=[self.profile.pk]), {"mode": "ai"})
        analysis = GapAnalysis.objects.get(is_current=True)
        self.assertEqual(analysis.source, Source.AI)
        concurrency = analysis.required.get(skill__name="Go concurrency")
        self.assertTrue(concurrency.skill.key.startswith("x-"))
        self.assertEqual(analysis.prerequisites.count(), 2)
        http = analysis.required.get(skill__name="Go HTTP services")
        self.assertEqual(sorted(http.transfers_from.values_list("official_id", flat=True)), [33, 377])

    def test_failed_ai_keeps_previous_analysis_and_offers_fallback(self):
        FakeEngine.script(gap_proposal())
        self.client.post(reverse("gap_run", args=[self.profile.pk]), {"mode": "ai"})
        previous = GapAnalysis.objects.get(is_current=True)
        FakeEngine.script(AIError(FailureKind.TIMEOUT), AIError(FailureKind.TIMEOUT))
        response = self.client.post(reverse("gap_run", args=[self.profile.pk]), {"mode": "ai"}, follow=True)
        self.assertEqual(GapAnalysis.objects.get(is_current=True), previous)
        self.assertContains(response, "Use skill-graph fallback")

    def test_invalid_ai_answer_twice_persists_nothing(self):
        bad = gap_proposal(skills=[])
        FakeEngine.script(bad, bad)
        self.client.post(reverse("gap_run", args=[self.profile.pk]), {"mode": "ai"})
        self.assertFalse(GapAnalysis.objects.exists())

    def test_fallback_uses_graph_and_is_labelled(self):
        self.client.post(reverse("gap_run", args=[self.profile.pk]), {"mode": "graph"})
        analysis = GapAnalysis.objects.get(is_current=True)
        self.assertEqual(analysis.source, Source.FALLBACK)
        self.assertEqual(analysis.required.get().status, RequiredSkill.Status.GAP)
        response = self.client.get(reverse("gap_analysis", args=[self.profile.pk]))
        self.assertContains(response, "FALLBACK")

    def test_learner_can_correct_add_and_remove(self):
        FakeEngine.script(gap_proposal())
        self.client.post(reverse("gap_run", args=[self.profile.pk]), {"mode": "ai"})
        analysis = GapAnalysis.objects.get(is_current=True)
        golang = analysis.required.get(skill__official_id=52)
        self.client.post(reverse("gap_skill_status", args=[golang.pk]), {"status": "transferable"})
        golang.refresh_from_db()
        self.assertTrue(golang.edited_by_learner)
        self.client.post(reverse("gap_skill_add", args=[self.profile.pk]), {"name": "gRPC", "status": "gap"})
        self.assertTrue(analysis.required.filter(skill__name="gRPC").exists())
        self.client.post(reverse("gap_skill_remove", args=[golang.pk]))
        self.assertFalse(analysis.required.filter(pk=golang.pk).exists())
        self.assertFalse(analysis.prerequisites.filter(requires=golang.skill).exists())

    def test_other_users_cannot_edit_my_analysis(self):
        FakeEngine.script(gap_proposal())
        self.client.post(reverse("gap_run", args=[self.profile.pk]), {"mode": "ai"})
        row = RequiredSkill.objects.first()
        intruder = go_learner("bo")
        self.client.force_login(intruder.user)
        self.assertEqual(self.client.post(reverse("gap_skill_remove", args=[row.pk])).status_code, 404)
