from django.test import TestCase, override_settings
from django.urls import reverse

from ai.engine import FakeEngine
from ai.errors import AIError, FailureKind
from learning.models import Lesson
from learning.rendering import render_markdown
from learning.services import current_lesson
from learning.tests.helpers import learner_with_path, lesson_payload
from planning import paths
from planning.models import PathProposal, Step
from planning.tests.factories import path_proposal


class RenderingSecurityTests(TestCase):
    def test_html_and_scripts_from_the_model_are_never_rendered(self):
        out = render_markdown('<script>alert(1)</script><img src=x onerror="x()"> [a](javascript:x())')
        self.assertNotIn("<script", out)
        self.assertNotIn("<img", out)
        self.assertNotIn("javascript:", out)

    def test_code_keeps_operators_escaped_and_highlighted(self):
        out = render_markdown("```go\nv := <-ch\n```")
        self.assertIn("&lt;-", out)
        self.assertIn('class="highlight"', out)

    def test_only_safe_mermaid_reaches_the_client(self):
        ok = render_markdown("```mermaid\nsequenceDiagram\n  A->>B: hi\n```")
        self.assertIn('<pre class="mermaid">', ok)
        bad = render_markdown('```mermaid\nflowchart LR\n  A --> B\n  click A "javascript:x()"\n```')
        self.assertNotIn('class="mermaid"', bad)
        directive = render_markdown("```mermaid\n%%{init: {}}%%\nflowchart LR\n A-->B\n```")
        self.assertNotIn('class="mermaid"', directive)

    def test_diagram_syntax_with_angle_brackets_renders_but_html_and_styling_do_not(self):
        fence = "```mermaid\n{}\n```"
        for src in (
            "classDiagram\n  class Store {\n    <<interface>>\n  }\n  Store <|-- PgStore",
            "stateDiagram-v2\n  state check <<choice>>\n  [*] --> check",
            "flowchart LR\n  A <--> B\n  B -->|n < 10| C",
            "timeline\n  title Request\n  t0 : handler starts\n  t1 : ctx cancelled",
            "mindmap\n  root((Context))\n    Deadline\n    Values",
        ):
            self.assertIn('<pre class="mermaid">', render_markdown(fence.format(src)), src)
        for src in (
            "flowchart LR\n  A[<b>x</b>] --> B",
            "flowchart LR\n  A --> B\n  style A fill:#f00",
            "mindmap\n  root\n    A::icon(fa fa-book)",
            "pie\n  \"a\" : 1",
        ):
            self.assertNotIn('class="mermaid"', render_markdown(fence.format(src)), src)
        self.assertIn("&lt;&lt;interface&gt;&gt;", render_markdown(fence.format("classDiagram\n  class S {\n    <<interface>>\n  }")))

    def test_a_semicolon_inside_sequence_text_does_not_break_the_diagram(self):
        # Mermaid ends a sequence statement at `;`: "not active; holder unchanged" was a parse error in the browser.
        src = "sequenceDiagram\n  Note over W,L: Original SELECT not active; holder unchanged\n  W->>L: done;\n"
        out = render_markdown(f"```mermaid\n{src}```")
        self.assertIn("not active#59; holder unchanged", out)
        self.assertIn("W-&gt;&gt;L: done;\n", out)  # a terminator at the end of a line stays as it is
        flow = render_markdown("```mermaid\nflowchart LR\n  A --> B; B --> C\n```")
        self.assertIn("A --&gt; B; B --&gt; C", flow)  # only sequence diagrams are changed

    def test_callouts_and_collapsed_answers(self):
        out = render_markdown("> [!WARNING] Careful.\n\n> [!ANSWER] It blocks.")
        self.assertIn('class="callout callout-warning"', out)
        self.assertIn("<details", out)


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class LessonTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.profile, self.path = learner_with_path(self)
        self.step = self.path.steps.get(key="goroutines")

    def test_lesson_is_generated_on_demand_and_persisted(self):
        self.assertEqual(self.client.get(reverse("study", args=[self.step.pk])).status_code, 200)
        self.assertFalse(Lesson.objects.exists())
        FakeEngine.script(lesson_payload())
        self.client.post(reverse("lesson_generate", args=[self.step.pk]))
        lesson = Lesson.objects.get()
        self.assertEqual(lesson.prompt_version, "5")
        # Context slice: earlier steps with their real state (not assumed mastered), later ones only named.
        sent = FakeEngine.calls[-1]["input"]
        self.assertIn("Go Basics: Objective of go-basics [to do, no lesson yet, no assessed answer]", sent)
        self.assertContains(self.client.get(reverse("study", args=[self.step.pk])), "How do goroutines run")
        self.step.refresh_from_db()
        self.assertEqual(self.step.status, Step.Status.IN_PROGRESS)

    def test_next_lesson_sees_earlier_progress_and_libraries(self):
        basics = self.path.steps.get(key="go-basics")
        paths.set_status(basics, Step.Status.DONE)
        Lesson.objects.create(step=basics, version=1, central_question="Q", is_current=True,
                              content_markdown='```go\nimport "github.com/jackc/pgx/v5"\n```')
        FakeEngine.script(lesson_payload())
        self.client.post(reverse("lesson_generate", args=[self.step.pk]))
        sent = FakeEngine.calls[-1]["input"]
        self.assertIn("[done, lesson generated, no assessed answer]", sent)
        self.assertIn("- github.com/jackc/pgx/v5", sent)

    def test_shallow_lesson_gets_one_corrective_retry(self):
        FakeEngine.script({"central_question": "Q", "content_markdown": "Too short."}, lesson_payload())
        self.client.post(reverse("lesson_generate", args=[self.step.pk]))
        self.assertIn("too short", FakeEngine.calls[-1]["input"])
        self.assertEqual(Lesson.objects.count(), 1)

    def test_a_diagram_the_renderer_would_drop_is_sent_back_for_correction(self):
        bad = lesson_payload()
        bad["content_markdown"] += "\n```mermaid\nflowchart LR\n  A[Promise<void>] --> B\n```\n"
        FakeEngine.script(bad, lesson_payload())
        self.client.post(reverse("lesson_generate", args=[self.step.pk]))
        self.assertIn("Mermaid diagram 1 ('flowchart LR'): forbidden syntax", FakeEngine.calls[-1]["input"])
        self.assertEqual(Lesson.objects.count(), 1)

    def test_failure_keeps_previous_lesson(self):
        FakeEngine.script(lesson_payload("Original"))
        self.client.post(reverse("lesson_generate", args=[self.step.pk]))
        FakeEngine.script(AIError(FailureKind.TIMEOUT), AIError(FailureKind.TIMEOUT))
        response = self.client.post(reverse("lesson_generate", args=[self.step.pk]), {"focus": "simpler"}, follow=True)
        self.assertContains(response, "The previous version is still here")
        self.assertEqual(current_lesson(self.step).central_question, "Original")

    def test_lesson_follows_an_equivalent_step_into_the_new_plan(self):
        FakeEngine.script(lesson_payload("Kept"))
        self.client.post(reverse("lesson_generate", args=[self.step.pk]))
        FakeEngine.script(path_proposal())
        self.client.post(reverse("path_propose", args=[self.profile.pk]), {"mode": "ai"})
        paths.apply_proposal(PathProposal.objects.latest("created_at"))
        new_step = self.profile.paths.get(is_active=True).steps.get(key="goroutines")
        self.assertEqual(current_lesson(new_step).central_question, "Kept")

    def test_other_users_cannot_open_my_study_page(self):
        other, _ = learner_with_path(self, "bo")
        self.assertEqual(self.client.get(reverse("study", args=[self.step.pk])).status_code, 404)
