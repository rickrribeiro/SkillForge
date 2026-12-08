"""Hierarchical planning, composition, localized regeneration, review and the diagnostic. FakeEngine only;
all fixtures are synthetic."""

from django.test import TestCase, override_settings
from django.urls import reverse

from ai.engine import FakeEngine
from ai.errors import AIError, FailureKind
from career.models import InterviewSession
from curriculum import architect, compose, diagnostic, phases, review
from curriculum.models import CurriculumMap, PhaseExpansion
from curriculum.schemas import CurriculumMapDraft
from curriculum.tests.factories import expansion, map_draft
from learning.tests.helpers import learner_with_path
from planning.gaps import build_gap_input
from planning.models import LearningPath, PathProposal, Step
from planning.paths import apply_proposal
from planning.tests.factories import go_learner


def problems_for(draft, goal):
    analysis = goal.analyses.get(is_current=True)
    try:
        architect.validate_map(analysis)(CurriculumMapDraft.model_validate(draft))
    except Exception as exc:  # noqa: BLE001
        return exc.problems
    return []


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class MapTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.goal, self.path = learner_with_path(self)

    def approved_map(self, draft=None):
        FakeEngine.script(draft or map_draft())
        self.client.post(reverse("curriculum_home", args=[self.goal.pk]))
        cmap = CurriculumMap.objects.latest("created_at")
        self.client.post(reverse("curriculum_map_action", args=[cmap.pk]), {"action": "approve"})
        cmap.refresh_from_db()
        return cmap

    def expand_all(self, cmap):
        FakeEngine.script(*(expansion(p["id"]) for p in cmap.content["phases"]))
        self.client.post(reverse("curriculum_map_action", args=[cmap.pk]), {"action": "expand_all"})

    # --- the map -------------------------------------------------------------------------
    def test_valid_map_passes_and_the_active_plan_is_untouched(self):
        self.assertEqual(problems_for(map_draft(), self.goal), [])
        cmap = self.approved_map()
        self.assertEqual(cmap.status, "approved")
        self.assertEqual(LearningPath.objects.get(goal=self.goal, is_active=True).pk, self.path.pk)
        self.assertIn("duration only, never scope", FakeEngine.calls[-1]["input"])

    def test_map_rules_catch_refs_priorities_presentations_ownership_and_milestones(self):
        d = map_draft()
        d["knowledge"][0]["skill_ref"] = "999"
        d["knowledge"][1]["depends_on"] = ["K1", "K5"]
        d["knowledge"].append({**d["knowledge"][0], "id": "K5", "skill_ref": "52", "priority": "optional", "treatment": "present"})
        d["phases"][2]["teaches"].append("K2")  # taught twice
        d["phases"][1]["receives"] = []  # K2 needs K1 from P1
        d["milestones"][0]["kind"] = "final"  # a first milestone replacing the goal
        found = "\n".join(problems_for(d, self.goal))
        for expected in ("skill_ref 999 is not a required skill", "depends on K5, which is only optional",
                         "only presented", "taught by both P2 and P3", "list K1 in P2.receives",
                         "Exactly one milestone must be final", "K5 (Go types and errors) is in the inventory but no phase teaches it"):
            self.assertIn(expected, found)

    def test_core_skill_needs_essential_knowledge_taught_in_depth_and_competencies_not_only_optional(self):
        d = map_draft()
        d["knowledge"][2]["treatment"] = "present"  # K3 is the only HTTP item
        d["knowledge"][3]["depends_on"] = ["K2"]
        d["competencies"][1]["knowledge"] = ["K3"]
        d["knowledge"][2]["priority"] = "optional"
        found = "\n".join(problems_for(d, self.goal))
        self.assertIn("Core skill x-go-http-services has no essential knowledge taught in depth", found)
        self.assertIn("C2 rests only on optional knowledge", found)

    def test_ai_failure_stores_nothing(self):
        FakeEngine.script(AIError(FailureKind.TIMEOUT, "slow"))
        self.client.post(reverse("curriculum_home", args=[self.goal.pk]))
        self.assertFalse(CurriculumMap.objects.exists())

    # --- phases --------------------------------------------------------------------------
    def test_phases_need_an_approved_map_receive_only_their_contract_and_are_checked(self):
        FakeEngine.script(map_draft())
        self.client.post(reverse("curriculum_home", args=[self.goal.pk]))
        cmap = CurriculumMap.objects.get()
        with self.assertRaises(ValueError):
            phases.expand(cmap, "P1", self.goal.user)
        cmap = self.approved_map()
        bad = expansion("P3")
        bad["steps"][1]["prerequisites"] = []
        bad["steps"] = [bad["steps"][1], bad["steps"][0]]  # the project comes before K3 is taught
        FakeEngine.script(bad, expansion("P3"))
        phases.expand(cmap, "P3", self.goal.user)
        call = FakeEngine.calls[-2]
        self.assertIn("cannot be the first to teach K3", FakeEngine.calls[-1]["input"])
        self.assertIn("Knowledge received from earlier phases", call["input"])
        self.assertNotIn("p1-types", call["input"])  # never other phases' steps
        self.assertIn("Adjacent phases (summary only)", call["input"])

    def test_failed_phase_keeps_the_others_and_resume_continues_from_it(self):
        cmap = self.approved_map()
        FakeEngine.script(expansion("P1"), AIError(FailureKind.UNAVAILABLE, "down"), AIError(FailureKind.UNAVAILABLE, "down"))
        self.client.post(reverse("curriculum_map_action", args=[cmap.pk]), {"action": "expand_all"})
        states = {s["phase"]["id"]: s["state"] for s in phases.phase_states(cmap)}
        self.assertEqual(states, {"P1": "done", "P2": "failed", "P3": "pending"})
        calls = len(FakeEngine.calls)
        FakeEngine.script(expansion("P2"), expansion("P3"))
        self.client.post(reverse("curriculum_map_action", args=[cmap.pk]), {"action": "expand_all"})
        self.assertEqual(len(FakeEngine.calls), calls + 2)  # P1 was not regenerated
        self.assertTrue(phases.all_done(cmap))

    # --- composition ---------------------------------------------------------------------
    def test_composition_resolves_cross_phase_links_and_applies_as_a_normal_plan(self):
        cmap = self.approved_map()
        self.expand_all(cmap)
        response = self.client.post(reverse("curriculum_map_action", args=[cmap.pk]), {"action": "compose"})
        proposal = PathProposal.objects.get(curriculum_map=cmap)
        self.assertRedirects(response, reverse("path_proposal", args=[proposal.pk]))
        self.assertIn({"step": "p2-goroutines", "knowledge": "K1", "requires": "p1-endpoint"}, proposal.manifest["cross_phase_links"])
        self.assertEqual(proposal.manifest["knowledge_to_steps"]["K4"], ["p3-service"])
        path = apply_proposal(proposal)
        service = path.steps.get(key="p3-service")
        self.assertEqual((service.kind, service.autonomy, service.deliverables), ("project", "independent", ["The service"]))
        self.assertTrue(service.central_question)
        self.assertEqual({s.key for s in path.steps.get(key="p2-goroutines").prerequisites.all()}, {"p1-endpoint"})
        self.assertEqual(path.modules.count(), 3)

    def test_received_knowledge_links_to_the_earlier_phase_never_to_a_sibling_step(self):
        cmap = self.approved_map()
        p3 = expansion("P3")
        p3["steps"][0]["knowledge"] = ["K3", "K1"]
        p3["steps"][1]["knowledge"] = ["K4", "K2", "K3", "K1"]
        p3["steps"][1]["prerequisites"] = []  # so a sibling step could only enter through a wrong link
        FakeEngine.script(expansion("P1"), expansion("P2"), p3)
        self.client.post(reverse("curriculum_map_action", args=[cmap.pk]), {"action": "expand_all"})
        links = compose.compose(cmap).manifest["cross_phase_links"]
        self.assertTrue(all(link["step"][:2] != link["requires"][:2] for link in links), links)
        self.assertNotIn("p3-handlers", {link["requires"] for link in links})

    def test_composition_refuses_missing_phases_and_untaught_knowledge(self):
        cmap = self.approved_map()
        FakeEngine.script(expansion("P1"))
        phases.expand(cmap, "P1", self.goal.user)
        with self.assertRaises(compose.CompositionError) as ctx:
            compose.compose(cmap)
        self.assertIn("Phase P2 is not generated", ctx.exception.problems[0])

    def test_regenerating_one_phase_keeps_progress_only_on_identical_steps(self):
        cmap = self.approved_map()
        self.expand_all(cmap)
        path = apply_proposal(compose.compose(cmap))
        for key in ("p1-types", "p3-handlers"):
            step = path.steps.get(key=key)
            step.status = Step.Status.DONE
            step.save()
        changed = expansion("P3")
        changed["steps"][0]["completion_criteria"] = ["Different criterion."]
        FakeEngine.script(changed)
        self.client.post(reverse("curriculum_map_action", args=[cmap.pk]),
                         {"action": "regenerate", "phase": "P3", "request": "Stricter criteria for handlers."})
        self.assertEqual(PhaseExpansion.objects.filter(map=cmap, phase_id="P1", status="done").count(), 1)
        proposal = compose.compose(cmap)
        path2 = apply_proposal(proposal)
        self.assertEqual(path2.steps.get(key="p1-types").status, "done")  # unchanged phase, same step
        handlers = path2.steps.get(key="p3-handlers")
        self.assertEqual((handlers.status, handlers.needs_recheck), ("todo", True))  # evidence never moves to new criteria
        self.assertIn("Stricter criteria", FakeEngine.calls[-1]["input"])

    def test_map_adjustment_reuses_phases_whose_contract_did_not_change(self):
        cmap = self.approved_map()
        self.expand_all(cmap)
        adjusted = map_draft()
        adjusted["phases"][2]["out_of_scope"] = "Deployment and tracing."
        FakeEngine.script(adjusted)
        self.client.post(reverse("curriculum_map_action", args=[cmap.pk]), {"action": "adjust", "request": "Leave tracing out of P3."})
        new = CurriculumMap.objects.get(version=2)
        self.assertIn("Requested adjustment", FakeEngine.calls[-1]["input"])
        architect.approve(new)
        calls = len(FakeEngine.calls)
        FakeEngine.script(expansion("P3"))
        while (pid := phases.next_pending(new)):
            phases.expand(new, pid, self.goal.user)
        self.assertEqual(len(FakeEngine.calls), calls + 1)  # only P3 changed
        self.assertEqual(PhaseExpansion.objects.filter(map=new, reused_from__isnull=False).count(), 2)

    # --- review --------------------------------------------------------------------------
    def test_review_checks_refs_and_quotes_allows_zero_findings_and_is_reused(self):
        cmap = self.approved_map()
        self.expand_all(cmap)
        bad = {"summary": "s", "findings": [{"severity": "important", "category": "granularity", "refs": ["P9"],
                                             "evidence": "invented text", "consequence": "c", "proposal": "p"}]}
        FakeEngine.script(bad, {"summary": "Sound.", "findings": []})
        first = review.review(cmap, self.goal.user)
        self.assertIn("refs ['P9'] must be existing ids", FakeEngine.calls[-1]["input"])
        self.assertIn("quote the curriculum exactly", FakeEngine.calls[-1]["input"])
        calls = len(FakeEngine.calls)
        self.assertEqual(review.review(cmap, self.goal.user).pk, first.pk)
        self.assertEqual(len(FakeEngine.calls), calls)

    def test_accepted_finding_on_a_phase_redesigns_only_that_phase_never_the_plan(self):
        cmap = self.approved_map()
        self.expand_all(cmap)
        finding = {"severity": "blocking", "category": "workshop_prerequisite", "refs": ["p3-service"],
                   "evidence": "absent: no step on HTTP error handling before the project", "consequence": "c", "proposal": "Add one."}
        FakeEngine.script({"summary": "One issue.", "findings": [finding]})
        rv = review.review(cmap, self.goal.user)
        FakeEngine.script(expansion("P3"))
        self.client.post(reverse("curriculum_map_action", args=[cmap.pk]),
                         {"action": "finding", "review": rv.pk, "index": 0, "decision": "accept"})
        rv.refresh_from_db()
        self.assertEqual(rv.findings[0]["decision"], "applied: P3 redesigned")
        self.assertIn("Reviewer finding (blocking", FakeEngine.calls[-1]["input"])
        self.assertEqual(LearningPath.objects.get(goal=self.goal, is_active=True).pk, self.path.pk)

    # --- isolation and pages -------------------------------------------------------------
    def test_maps_are_private_and_pages_render(self):
        cmap = self.approved_map()
        self.expand_all(cmap)
        for url in (reverse("curriculum_home", args=[self.goal.pk]), reverse("curriculum_map", args=[cmap.pk]),
                    reverse("curriculum_diagnostic", args=[self.goal.pk]), reverse("learning_path", args=[self.goal.pk])):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        other = go_learner("eve")
        self.client.force_login(other.user)
        self.assertEqual(self.client.get(reverse("curriculum_map", args=[cmap.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("curriculum_map_action", args=[cmap.pk]), {"action": "approve"}).status_code, 404)

    def test_mode_recommendation_ignores_weekly_hours(self):
        before = architect.recommend_mode(self.goal)
        self.goal.weekly_hours = 1
        self.goal.save()
        self.assertEqual(architect.recommend_mode(self.goal), before)


def plan(*topics, useful=True):
    return {"useful": useful, "reason": "Your PostgreSQL level does not say whether locking is covered.",
            "topics": [{"competency": name, "skill_ref": ref, "uncertainty": "Declared, not shown.",
                        "plan_impact": "Where the plan starts.", "known_basis": "Advanced, self-reported."}
                       for name, ref in topics]}


def move(competency, question="What happens when two transactions update one row?", action="ask"):
    return {"action": action, "competency": competency, "question": question, "probe": "locking"}


def result(rec="refresh_then_build", coverage="investigated", findings=None):
    return {"summary": "Rusty on locking.", "limitations": "Typed answers only.",
            "topics": [{"competency": "PostgreSQL", "coverage": coverage, "declared": "Advanced", "observed": "Knows MVCC.",
                        "gaps": "Row locks.", "remaining_uncertainty": "Deadlocks.", "recommendation": rec, "rationale": "r"}],
            "findings": findings if findings is not None else [
                {"competency": "PostgreSQL", "dimension": "mechanism", "kind": "gap", "observation": "Mixes isolation and locks.",
                 "evidence": "the second one waits", "turn": 1}]}


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class DiagnosticTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.goal = go_learner()
        self.client.force_login(self.goal.user)
        self.url = reverse("curriculum_diagnostic", args=[self.goal.pk])

    def run_diagnostic(self, *assessments):
        FakeEngine.script(plan(("PostgreSQL", "14"), ("Async Python", "new:Async Python")))
        self.client.post(self.url, {"action": "plan"})
        session = InterviewSession.objects.get(purpose="diagnostic")
        FakeEngine.script(move("PostgreSQL"))
        self.client.post(self.url, {"action": "start", "session": session.pk, "topic": ["0"], "minutes": "9"})
        FakeEngine.script(move("PostgreSQL", action="finish"))
        self.client.post(reverse("career_interview_action", args=[session.pk]),
                         {"action": "answer", "answer": "I think the second one waits until the first commits."})
        FakeEngine.script(*assessments)
        self.client.post(reverse("career_interview_action", args=[session.pk]), {"action": "assess"})
        session.refresh_from_db()
        return session

    def test_gate_recommends_only_when_the_plan_would_build_on_unverified_knowledge(self):
        self.assertTrue(diagnostic.recommendation(self.goal)[0])  # intermediate+ declarations
        self.goal.profile.skills.all().delete()
        self.assertFalse(diagnostic.recommendation(self.goal)[0])

    def test_plan_rejects_unknown_refs_and_a_useless_diagnostic_creates_no_topics(self):
        FakeEngine.script(plan(("Thing", "99999")), plan(useful=False))
        self.client.post(self.url, {"action": "plan"})
        self.assertIn("99999 ('Thing') is not an official skill", FakeEngine.calls[-1]["input"])
        self.assertEqual(InterviewSession.objects.get().plan, [])

    def test_adaptive_session_uses_the_diagnostic_contract_and_no_false_mastery(self):
        session = self.run_diagnostic(result(rec="build_on_it"), result())
        probe = FakeEngine.calls[2]
        self.assertIn("diagnostic before planning", probe["instructions"].lower())
        self.assertIn("Declared, not shown.", probe["input"])
        self.assertIn("build_on_it needs a fully investigated topic and a quoted strength", FakeEngine.calls[-1]["input"])
        self.assertEqual(session.assessment.competencies[0]["recommendation"], "refresh_then_build")
        self.assertEqual(session.skills.count(), 1)  # the learner kept one topic

    def test_confirmed_result_with_learner_correction_reaches_planning_only_after_confirmation(self):
        session = self.run_diagnostic(result())
        self.assertNotIn("Diagnostic before planning", build_gap_input(self.goal))
        self.client.post(self.url, {"action": "confirm", "session": session.pk, "rec-0": "teach_from_fundamentals",
                                    "note-0": "Last used in 2019."})
        text = build_gap_input(self.goal)
        self.assertIn("Diagnostic before planning (confirmed by the learner)", text)
        self.assertIn("Teach from the fundamentals (changed by the learner); learner's note: Last used in 2019.", text)
        self.assertIn("not mastery", text)

    def test_diagnostics_stay_out_of_interviews_and_readiness(self):
        self.run_diagnostic(result())
        page = self.client.get(reverse("career_interviews", args=[self.goal.pk]))
        self.assertNotContains(page, "diagnostic")
        from career import readiness

        self.assertFalse(readiness._interview_results(self.goal))

    def test_ai_failure_keeps_the_answers(self):
        session = self.run_diagnostic(AIError(FailureKind.UNAVAILABLE, "down"), AIError(FailureKind.UNAVAILABLE, "down"))
        self.assertEqual(session.status, "ended")
        self.assertEqual(session.turns.get().answer, "I think the second one waits until the first commits.")
