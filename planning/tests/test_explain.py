"""The plan explains itself from existing data: evidence on steps, waiting suggestions, gap status, change reasons."""

from django.test import TestCase, override_settings
from django.urls import reverse

from ai.engine import FakeEngine
from learning.models import Adaptation, Attempt, Exercise
from learning.practice import decide
from learning.tests.helpers import learner_with_path
from planning.models import Step
from planning.paths import diff_against


def evidence(step, verdict="partial", kind=Adaptation.Kind.REMEDIAL_STEP):
    exercise = Exercise.objects.create(step=step, kind="conceptual", title="Who waits on a channel?",
                                       prompt_markdown="Explain.", criteria=["Explains blocking"], reference_answer="r")
    attempt = Attempt.objects.create(exercise=exercise, answer="synthetic answer", condition="independent",
                                     verdict=verdict, feedback="f")
    payload = {"title": "Focused practice: channels", "objective": "Practise unbuffered sends.",
               "practice": "Two exercises.", "completion_criteria": ["A correct unaided answer."], "effort_hours": 1.5}
    return Adaptation.objects.create(step=step, attempt=attempt, kind=kind, difficulty="who blocks on an unbuffered send",
                                     rationale="Practise unbuffered sends.", payload=payload)


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class ExplainablePlanTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.goal, self.path = learner_with_path(self)
        self.step = self.path.steps.order_by("order").first()

    def test_plan_shows_evidence_waiting_suggestion_and_gap_status(self):
        evidence(self.step)
        page = self.client.get(reverse("learning_path", args=[self.goal.pk]))
        self.assertContains(page, "partial understanding")
        self.assertContains(page, "suggestion waiting")
        self.assertContains(page, "Evidence on this step")
        self.assertContains(page, 'class="tag-gap" title="Gap: new for you"')

    def test_dashboard_lists_the_waiting_suggestion_with_its_source(self):
        evidence(self.step)
        page = self.client.get(reverse("dashboard"))
        self.assertContains(page, "Evidence waiting for you")
        self.assertContains(page, "who blocks on an unbuffered send")
        self.assertContains(page, "Who waits on a channel?")

    def test_evidence_driven_change_explains_itself_and_does_not_flag_untouched_steps(self):
        done = self.path.steps.order_by("order")[1]
        done.status = Step.Status.DONE
        done.save()
        _, proposal = decide(evidence(self.step), accept=True)
        page = self.client.get(reverse("path_proposal", args=[proposal.pk]))
        self.assertContains(page, "Why this change")
        self.assertContains(page, "from exercise evidence")
        self.assertContains(page, "EVIDENCE · no AI call")
        self.assertNotContains(page, "AI · Learning Planner")
        notes = [i.get("note") for i in proposal.diff["steps"]]
        self.assertIn("moved, progress kept", notes)  # the done step shifted down one place
        self.assertEqual(sum(1 for n in notes if n), 1)  # untouched to-do steps are not flagged
        added = next(s for m in proposal.payload["modules"] for s in m["steps"] if s["key"].startswith("practice-"))
        self.assertEqual(added["rationale"], "Added after an exercise showed difficulty with who blocks on an unbuffered send.")

    def test_renamed_step_is_noted(self):
        from planning.schemas import PathProposalSchema

        payload = {"title": self.path.title, "overview": "o", "modules": []}
        for module in self.path.modules.all():
            steps = [{"key": s.key, "title": s.title + (" (renamed)" if s.pk == self.step.pk else ""), "kind": s.kind,
                      "objective": s.objective, "skills": [k.key for k in s.skills.all()], "rationale": s.rationale,
                      "prerequisites": [p.key for p in s.prerequisites.all()], "effort_hours": float(s.effort_hours),
                      "outcome": s.outcome, "practice": s.practice, "completion_criteria": s.completion_criteria,
                      "same_meaning_as_current": True}
                     for s in module.steps.all()]
            payload["modules"].append({"title": module.title, "objective": module.objective, "steps": steps})
        diff = diff_against(self.path, PathProposalSchema.model_validate(payload))
        self.assertEqual([i["note"] for i in diff["steps"] if i.get("note")], ["renamed, progress kept"])
