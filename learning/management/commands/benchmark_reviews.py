"""Run the lesson-review specialists once each on fixed fixtures and export the results.

Usage: uv run python manage.py benchmark_reviews --dir var/validation/lesson-enhancement [--only A,C]

Expects ``<dir>/fixtures/`` with A-original-masterclass.md (an existing lesson, not
regenerated), B-technical-mutated.md, E-accessibility-excerpt.md and
F-freshness-excerpt.md. Answer keys stay in that folder and are never sent.

Runs on the synthetic ``validation-learner`` (from ``validate_scenario``), on its
"Verify Cancellation at PostgreSQL" step. The original masterclass becomes that
step's current lesson; fixtures B, E and F are temporary non-current versions that
are deleted after their results are exported. Results go to ``<dir>/results/``.
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone

from ai.errors import AIError
from learning import review
from learning.models import Lesson
from planning.models import Step

CENTRAL_QUESTION = (
    "How do you carry an HTTP request’s cancellation through sqlc to PostgreSQL, and prove that the "
    "database stopped the blocked statement before its lock was released?"
)
BENCHMARKS = {
    "A": ("visual", "A-original-masterclass.md"),
    "B": ("technical", "B-technical-mutated.md"),
    "C": ("pedagogical", "A-original-masterclass.md"),
    "D": ("examples", "A-original-masterclass.md"),
    "E": ("accessibility", "E-accessibility-excerpt.md"),
    "F": ("freshness", "F-freshness-excerpt.md"),
}


class Command(BaseCommand):
    help = "Benchmark the lesson-review specialists (one real call each)."

    def add_arguments(self, parser):
        parser.add_argument("--dir", required=True)
        parser.add_argument("--only", default="ABCDEF")

    def handle(self, *args, **options):
        base = Path(options["dir"])
        # Each run writes its own folder: earlier results are never overwritten.
        fixtures, out = base / "fixtures", base / "results" / timezone.now().strftime("%Y%m%d-%H%M%S")
        out.mkdir(parents=True, exist_ok=False)
        step = (
            Step.objects.filter(path__goal__profile__user__username="validation-learner", path__is_active=True)
            .filter(Q(key__contains="cancel"))
            .select_related("path__goal")
            .first()
        )
        if not step:
            raise CommandError("Run validate_scenario first: no synthetic step about cancellation.")
        original_text = (fixtures / "A-original-masterclass.md").read_text()
        original = Lesson.objects.filter(step=step, content_markdown=original_text).first()
        if not original:
            Lesson.objects.filter(step=step).update(is_current=False)
            original = Lesson.objects.create(
                step=step, version=1, central_question=CENTRAL_QUESTION, content_markdown=original_text,
                prompt_version="1", model="gpt-6.2-sol",
            )
        for letter in options["only"].replace(",", ""):
            specialist, fixture = BENCHMARKS[letter]
            text = (fixtures / fixture).read_text()
            temporary = text != original_text
            lesson = (
                Lesson.objects.create(step=step, version=90 + ord(letter) - 64, is_current=False,
                                      central_question=CENTRAL_QUESTION, content_markdown=text,
                                      focus=f"Benchmark fixture {letter}")
                if temporary else original
            )
            self.stdout.write(f"{letter}: {specialist} on {fixture} …")
            try:
                result = review.run_review(lesson, specialist)
                data = self.export(result)
            except AIError as exc:
                data = {"specialist": specialist, "status": "failed", "failure": exc.user_message}
            data.update({"benchmark": letter, "fixture": fixture})
            (out / f"{letter}-{specialist}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False))
            (out / f"{letter}-{specialist}.md").write_text(self.markdown(data))
            if temporary:
                lesson.delete()
            self.stdout.write(f"   {data.get('status')} · {len(data.get('findings', []))} findings")
        self.stdout.write(self.style.SUCCESS(f"Results: {out}"))

    def export(self, r) -> dict:
        return {
            "specialist": r.specialist,
            "status": r.status,
            "model": r.model,
            "prompt_version": r.prompt_version,
            "input_tokens": r.input_tokens,
            "output_tokens": r.output_tokens,
            "duration_s": round((r.duration_ms or 0) / 1000, 1),
            "summary": r.summary,
            "findings": [
                {
                    "ref": f.ref, "id": f.pk, "severity": f.severity, "category": f.category, "section": f.section,
                    "operation": f.operation, "verification": f.verification, "affects_exercises": f.affects_exercises,
                    "evidence": f.evidence, "evidence_found_in_lesson": f.evidence_found, "problem": f.problem,
                    "rationale": f.rationale, "proposal": f.proposal, "anchor": f.anchor,
                    "content_markdown": f.content_markdown, "check_status": f.status, "invalid_reason": f.invalid_reason,
                }
                for f in r.findings.all()
            ],
        }

    def markdown(self, d: dict) -> str:
        lines = [f"# Benchmark {d['benchmark']} — {d['specialist']} on `{d['fixture']}`", ""]
        if d["status"] != "succeeded":
            return "\n".join(lines + [f"**Failed:** {d.get('failure')}"])
        lines += [
            f"Model {d['model']} · prompt v{d['prompt_version']} · {d['input_tokens']} input / {d['output_tokens']} output tokens · {d['duration_s']} s",
            "", f"**Summary:** {d['summary']}", "", f"**Findings:** {len(d['findings'])}", "",
        ]
        for f in d["findings"]:
            lines += [
                f"## {f['ref']} · {f['severity']} · {f['category']} · `{f['operation']}`"
                + (f" · {f['verification']}" if f["verification"] != "not_needed" else ""),
                "",
                f"- **Section:** {f['section']}",
                f"- **Evidence:** “{f['evidence']}”" + ("" if f["evidence_found_in_lesson"] else " _(not found verbatim in the lesson)_"),
                f"- **Problem:** {f['problem']}",
                f"- **Rationale:** {f['rationale']}",
                f"- **Proposal:** {f['proposal']}",
                f"- **Deterministic check:** {f['check_status']}" + (f" — {f['invalid_reason']}" if f["invalid_reason"] else ""),
                f"- **Affects exercises:** {f['affects_exercises']}",
            ]
            if f["anchor"]:
                lines += ["", "Anchor:", "", "````text", f["anchor"], "````"]
            if f["content_markdown"]:
                lines += ["", "Proposed content:", "", "`````markdown", f["content_markdown"], "`````"]
            lines.append("")
        return "\n".join(lines)
