"""Specialist lesson reviews: proposals are checked deterministically and applied only by the learner."""

from django.test import TestCase, override_settings
from django.urls import reverse

from ai.engine import FakeEngine
from ai.errors import AIError, FailureKind
from ai.models import InFlight
from learning import review
from learning.models import Attempt, Exercise, Lesson, LessonReview, ReviewFinding
from learning.rendering import render_markdown
from learning.services import current_lesson
from learning.tests.helpers import learner_with_path
from planning import paths
from planning.models import Step

LESSON = """## The problem

Requests that outlive their caller waste connections.

## Mental model

Cancellation is a signal, not a kill switch.

```go
ctx, cancel := context.WithCancel(r.Context())
defer cancel()
```

## Key takeaways

- Pass the request context down.
- Cancellation is a signal.
"""


def finding(op="insert_after_section", anchor="## Mental model", content="> [!NOTE] A short note.", **extra):
    data = {
        "category": "mechanism", "severity": "important", "section": "Mental model",
        "evidence": "Cancellation is a signal, not a kill switch.", "problem": "Missing step.",
        "rationale": "The learner comes from Node.js.", "proposal": "Add a note.", "operation": op,
        "anchor": anchor, "content_markdown": content, "verification": "not_needed", "affects_exercises": False,
    }
    data.update(extra)
    return data


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class ReviewTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.goal, self.path = learner_with_path(self)
        self.step = self.path.steps.get(key="goroutines")
        self.lesson = Lesson.objects.create(step=self.step, central_question="Why cancel?", content_markdown=LESSON)

    def run_review(self, *findings, specialist="technical", **post):
        FakeEngine.script({"summary": "Checked.", "findings": list(findings)})
        return self.client.post(reverse("review_run", args=[self.step.pk]), {"specialist": [specialist], **post}, follow=True)

    def findings(self):
        return list(ReviewFinding.objects.order_by("pk"))

    def apply(self, *items, **post):
        return self.client.post(reverse("review_decide", args=[self.step.pk]),
                                {"action": "apply", "finding": [f.pk for f in items], **post}, follow=True)

    # contract and deterministic checks -------------------------------------------
    def test_specialist_gets_one_copy_of_the_lesson_and_its_contract(self):
        self.run_review(specialist="pedagogical")
        call = FakeEngine.calls[-1]
        self.assertEqual(call["input"].count("Cancellation is a signal, not a kill switch."), 1)
        self.assertIn("Earlier steps with what the learner has really done", call["input"])
        self.assertIn("Zero findings is a valid", call["instructions"])
        self.assertEqual(LessonReview.objects.get().prompt_version, "1+1")

    def test_anchors_must_exist_once_and_content_must_be_safe(self):
        self.run_review(
            finding(anchor="## Not a section"),
            finding(op="replace", anchor="Cancellation is a signal", content="x"),  # occurs twice
            finding(content="<script>alert(1)</script>"),
            finding(content="```mermaid\nflowchart LR\n  A --> B\n  click A \"https://x\"\n```"),
            finding(op="replace", anchor="Pass the request context down.", content="Pass `<-ctx.Done()` down."),
            finding(evidence="A quote the lesson does not contain"),
        )
        f = self.findings()
        self.assertIn("no section titled", f[0].invalid_reason)
        self.assertIn("occurs 2 times", f[1].invalid_reason)
        self.assertIn("raw HTML", f[2].invalid_reason)
        self.assertIn("Mermaid", f[3].invalid_reason)
        self.assertEqual(f[4].status, "open")  # `<-` inside inline code is code, not HTML
        self.assertFalse(f[5].evidence_found)

    def test_a_change_inside_a_code_block_is_judged_in_context(self):
        self.run_review(
            finding(op="replace", anchor="defer cancel()\n```", content="defer cancel() // always\n```"),
            finding(op="replace", anchor="defer cancel()\n```", content="defer cancel()"),  # would leave the block open
        )
        kept, broken = self.findings()
        self.assertEqual(kept.status, "open")
        self.assertIn("unclosed", broken.invalid_reason)

    def test_zero_findings_is_a_valid_result(self):
        response = self.run_review()
        self.assertContains(response, "found nothing worth changing")

    def test_freshness_review_cannot_rewrite_content(self):
        self.run_review(finding(op="replace", anchor="Pass the request context down.", content="Use v2."),
                        finding(verification="version_dependent"), specialist="freshness")
        replaced, note = self.findings()
        self.assertEqual(replaced.status, "invalid")
        self.assertEqual(note.status, "open")

    # applying ------------------------------------------------------------------------
    def test_selected_proposals_create_a_new_version_and_keep_the_original(self):
        self.run_review(finding(op="insert_before_section", anchor="## Key takeaways", content="## Try it\n\nCancel twice."),
                        finding(op="replace", anchor="Pass the request context down.", content="Pass `r.Context()` down."),
                        finding(content="> [!NOTE] Unselected."))
        first, second, third = self.findings()
        self.apply(first, second)
        new = current_lesson(self.step)
        self.assertEqual((new.version, new.based_on, new.prompt_version), (2, self.lesson, "review"))
        self.assertIn("## Try it\n\nCancel twice.\n\n## Key takeaways", new.content_markdown)
        self.assertIn("Pass `r.Context()` down.", new.content_markdown)
        self.assertNotIn("Unselected", new.content_markdown)
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.content_markdown, LESSON)
        self.assertEqual(ReviewFinding.objects.get(pk=third.pk).status, "open")
        # The remaining proposal still fits the composed version and can be applied after it.
        self.apply(third)
        self.assertEqual(current_lesson(self.step).version, 3)

    def test_conflicting_proposals_are_flagged_and_not_applied_together(self):
        self.run_review(finding(op="replace", anchor="Pass the request context down.", content="A."), specialist="technical")
        self.run_review(finding(op="replace", anchor="- Pass the request context down.\n- Cancellation", content="B."),
                        specialist="accessibility")
        a, b = self.findings()
        page = self.client.get(reverse("review_center", args=[self.step.pk]))
        self.assertContains(page, f"Conflicts with {b.ref}")
        response = self.apply(a, b)
        self.assertContains(response, "change the same passage")
        self.assertEqual(current_lesson(self.step), self.lesson)

    def test_removal_needs_explicit_confirmation(self):
        self.run_review(finding(op="remove", anchor="- Cancellation is a signal.\n", content=""))
        (f,) = self.findings()
        self.assertContains(self.apply(f), "confirm the removal")
        self.apply(f, confirm_remove="1")
        self.assertNotIn("- Cancellation is a signal.", current_lesson(self.step).content_markdown)

    def test_proposal_for_a_regenerated_lesson_is_stale(self):
        self.run_review(finding())
        (f,) = self.findings()
        self.lesson.is_current = False
        self.lesson.save()
        Lesson.objects.create(step=self.step, version=2, central_question="Q", content_markdown=LESSON)
        self.assertContains(self.apply(f), "another version of the lesson")

    def test_undo_restores_the_previous_version_and_reopens_proposals(self):
        self.run_review(finding())
        (f,) = self.findings()
        self.apply(f)
        self.client.post(reverse("review_undo", args=[self.step.pk]))
        self.assertEqual(current_lesson(self.step), self.lesson)
        self.assertEqual(ReviewFinding.objects.get().status, "open")
        self.assertEqual(Lesson.objects.count(), 2)  # the composed version stays in the history

    def test_applying_never_touches_exercises_answers_or_progress(self):
        paths.set_status(self.step, Step.Status.DONE)
        exercise = Exercise.objects.create(step=self.step, order=0, kind="conceptual", title="E",
                                           prompt_markdown="P", criteria=["c"], hint="h", reference_answer="r")
        Attempt.objects.create(exercise=exercise, answer="a", condition="independent", verdict="correct",
                               criteria_results=[], feedback="ok")
        self.run_review(finding(affects_exercises=True))
        response = self.apply(*self.findings())
        self.assertContains(response, "may affect this step")
        self.step.refresh_from_db()
        self.assertEqual(self.step.status, Step.Status.DONE)
        self.assertEqual((Exercise.objects.count(), Attempt.objects.count()), (1, 1))

    def test_composed_lesson_renders_supported_resources(self):
        self.run_review(finding(content="```mermaid\nsequenceDiagram\n  A->>B: cancel\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |"))
        self.apply(*self.findings())
        html = render_markdown(current_lesson(self.step).content_markdown)
        self.assertIn('class="mermaid"', html)
        self.assertIn("<table>", html)

    # running -------------------------------------------------------------------------
    def test_a_failed_specialist_keeps_the_others(self):
        FakeEngine.script({"summary": "Fine.", "findings": [finding()]},
                          AIError(FailureKind.TIMEOUT), AIError(FailureKind.TIMEOUT))
        response = self.client.post(reverse("review_run", args=[self.step.pk]),
                                    {"specialist": ["technical", "visual"]}, follow=True)
        self.assertContains(response, "Some reviews failed")
        self.assertEqual(list(LessonReview.objects.order_by("pk").values_list("specialist", "status")),
                         [("technical", "succeeded"), ("visual", "failed")])
        self.assertEqual(current_lesson(self.step).content_markdown, LESSON)

    def test_results_for_the_same_version_are_reused_unless_asked(self):
        self.run_review(finding())
        calls = len(FakeEngine.calls)
        self.assertContains(self.run_review(), "results reused")
        self.assertEqual(len(FakeEngine.calls), calls)
        self.run_review(rerun="1")
        self.assertEqual(LessonReview.objects.count(), 2)

    def test_review_is_refused_while_one_is_running(self):
        InFlight.objects.create(key=f"review:{self.step.pk}", label="Reviewing this masterclass")
        self.assertContains(self.run_review(finding()), "already running")
        self.assertFalse(LessonReview.objects.exists())

    def test_other_learners_cannot_see_or_apply_reviews(self):
        self.run_review(finding())
        other_goal, _ = learner_with_path(self, "bo")
        self.assertEqual(self.client.get(reverse("review_center", args=[self.step.pk])).status_code, 404)
        self.client.post(reverse("review_decide", args=[self.step.pk]), {"action": "apply", "finding": [self.findings()[0].pk]})
        self.assertEqual(current_lesson(self.step), self.lesson)


class ComposeTests(TestCase):
    def test_inserts_at_one_point_keep_specialist_order(self):
        class F:
            def __init__(self, pk, specialist, content):
                self.pk, self.operation, self.anchor, self.content_markdown = pk, "insert_after_section", "## Mental model", content
                self.review = type("R", (), {"specialist": specialist})()
        text = review.compose(LESSON, [F(2, "visual", "VISUAL"), F(1, "technical", "TECH")])
        self.assertLess(text.index("TECH"), text.index("VISUAL"))
        self.assertLess(text.index("VISUAL"), text.index("## Key takeaways"))
        self.assertLess(text.index("defer cancel()"), text.index("TECH"))

    def test_headings_inside_code_blocks_are_not_sections(self):
        text = "## A\n\n```bash\n# not a heading\n```\n\n## B\n"
        self.assertEqual([h[2] for h in review.headings(text)], ["A", "B"])
