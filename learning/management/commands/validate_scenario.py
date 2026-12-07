"""Run one complete synthetic scenario against the real AI and export every artifact.

Usage: uv run python manage.py validate_scenario [--until-plan]

``--until-plan`` stops after the interview, gap analysis and learning path
(three agents), for checking planning changes without regenerating lessons.

Artifacts go to var/validation/<timestamp>/ (git-ignored). The synthetic learner's
interview answers and the partially correct exercise answer are written by the
model playing a fixed persona; this is labelled in every file that contains them.
No credentials or tokens are written.
"""

import json
import time
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone
from pydantic import BaseModel

from ai.engine import get_engine
from ai.models import AIRun
from catalog.models import Skill
from learning import practice, services, state
from learning.models import Adaptation
from planning import gaps, paths
from profiles import interview as interview_service
from profiles.management.commands.seed_demo import DECLARED
from profiles.models import DeclaredSkill, LearnerProfile, LearningGoal

USERNAME = "validation-learner"

PERSONA = """You play a synthetic learner for a product test. Facts (stay consistent, invent nothing else important):
- Senior backend engineer, 9 years, TypeScript/Node.js (Express, NestJS), PostgreSQL, Docker, AWS (ECS, Lambda, SQS).
- Deep knowledge of the Node.js event loop, async/await, promises, streams; used worker_threads once.
- Has done the official Go tour only; never shipped Go.
- Reason for Go: will move in about 3 months to a team that maintains Go HTTP microservices on PostgreSQL;
  joining an existing codebase (chi router, sqlc, standard library heavy), not starting a new one.
- About 6 hours per week, mostly weekends. Prefers building over reading; wants to really understand concurrency.
- Does not know gRPC or Kubernetes well; the team uses Kubernetes but platform engineers own it.
Answer like a busy engineer: 1-3 sentences, concrete. Never mention you are simulated."""


class PersonaAnswer(BaseModel):
    answer: str


class Command(BaseCommand):
    help = "Run the synthetic Node.js → Go scenario with the real AI and export artifacts."

    def add_arguments(self, parser):
        parser.add_argument("--until-plan", action="store_true", help="Stop after the learning path.")

    def handle(self, *args, **options):
        self.until_plan = options["until_plan"]
        self.started = timezone.now()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.out = Path(settings.VAR_DIR) / "validation" / stamp
        self.out.mkdir(parents=True, exist_ok=True)
        self.persona_calls = []
        self.failures = []
        self.engine = get_engine()

        profile = self.make_profile()
        self.write("01-profile.md", self.profile_md(profile))
        try:
            self.run(profile)
        except Exception as exc:  # keep partial artifacts and record the failure
            self.failures.append(f"Scenario stopped: {type(exc).__name__}: {exc}")
            raise
        finally:
            self.write("99-calls.md", self.calls_md())
            self.stdout.write(self.style.SUCCESS(f"Artifacts: {self.out}"))

    # --- scenario -------------------------------------------------------------

    def run(self, profile):
        # Interview
        interview = interview_service.start(profile)
        while interview.pending_question:
            q = interview.pending_question
            answer = self.persona(f"The interviewer asks: {q['text']}\n(Why it matters: {q['why']})")
            interview = interview_service.answer(interview, answer)
        interview_service.save_briefing(interview, interview.briefing, interview.suggested_granularity)
        profile.refresh_from_db()
        self.write("02-interview.md", self.interview_md(interview, profile))

        # Gap analysis
        analysis = gaps.analyze_with_ai(profile)
        gaps.confirm(analysis)
        self.write("03-gap-analysis.md", self.gap_md(analysis))

        # Learning path
        proposal = paths.propose_with_ai(profile)
        path = paths.apply_proposal(proposal)
        self.write("04-learning-path.md", self.path_md(path, profile))
        if self.until_plan:
            return

        # Masterclass for a foundational unit teaching a real gap
        gap_ids = set(analysis.required.filter(status="gap").values_list("skill_id", flat=True))
        step = next(
            (s for s in path.steps.prefetch_related("skills") if s.kind == "foundation"
             and gap_ids & {k.pk for k in s.skills.all()}),
            path.steps.first(),
        )
        lesson = services.generate_lesson(step)
        self.write("05-masterclass.md", self.lesson_md(step, lesson))

        # Exercises
        exercises = practice.generate_exercises(step)
        self.write("06-exercises.md", self.exercises_md(step, exercises))

        # Synthetic partially correct answer to the first exercise
        exercise = exercises[0]
        answer = self.persona(
            "Answer this exercise as yourself. Get the main idea partly right but include one plausible "
            "misconception carried over from Node.js; do not say that anything is wrong or uncertain.\n\n"
            f"{exercise.prompt_markdown}"
        )
        self.write("07-synthetic-answer.md", "\n".join([
            "# Synthetic answer (partially correct by design)",
            "",
            "_Written by the model playing the synthetic learner persona, instructed to be partly right "
            "with one Node.js-induced misconception. Not a real learner._",
            "",
            f"**Exercise:** {exercise.title}",
            "",
            answer,
        ]))

        attempt = practice.assess(exercise, answer)
        self.write("08-assessment.md", self.assessment_md(exercise, attempt))

        before = state.compute(analysis, path)
        self.write("10-learning-state-before.md", self.state_md("before the adaptation", before, path))

        adaptation = Adaptation.objects.filter(attempt=attempt).first()
        lines = ["# Adaptation proposal", ""]
        if not adaptation:
            lines.append("The assessor recommended no adaptation.")
        else:
            lines += [
                f"- **Kind:** {adaptation.get_kind_display()}",
                f"- **Difficulty:** {adaptation.difficulty}",
                f"- **Rationale:** {adaptation.rationale}",
                f"- **Evidence:** verdict {attempt.get_verdict_display().lower()}; misconception: {attempt.misconception or '-'}",
            ]
            if adaptation.payload:
                lines += ["", "## Proposed remedial step", "```json", json.dumps(adaptation.payload, indent=2), "```"]
            outcome = practice.decide(adaptation, accept=True)
            lines += ["", "## Accepted — what happened"]
            kind, value = outcome
            if kind == "proposal":
                lines += ["Plan change proposed (reviewed diff):", "```json", json.dumps(value.diff, indent=2), "```"]
                path = paths.apply_proposal(value)
                lines.append(f"Applied as plan v{path.version}.")
            elif kind == "explanation":
                ask, misconception = value
                extra = services.generate_explanation(step, ask, source="adaptation", misconception=misconception)
                lines.append("Complementary explanation added (the lesson is unchanged); see 09-explanation.md.")
                self.write("09-explanation.md", "\n".join([
                    f"# {extra.title}", "", f"_Complement to lesson v{lesson.version}. Request:_ {extra.request}", "",
                    extra.content_markdown,
                ]))
            elif kind == "exercise":
                extra = practice.generate_exercises(step, focus=value, count=1)
                lines.append("Targeted exercise added:")
                lines.append(self.exercises_md(step, extra))
            else:
                lines.append(f"Learner sent to study “{value.title}”.")
        self.write("09-adaptation.md", "\n".join(lines))

        path = paths.active_path(profile)
        after = state.compute(gaps.current_analysis(profile), path)
        self.write("11-learning-state-after.md", self.state_md("after the adaptation", after, path))

    # --- helpers --------------------------------------------------------------

    def persona(self, question: str) -> str:
        t0 = time.monotonic()
        result = self.engine.complete(
            instructions=PERSONA, input=question, schema=PersonaAnswer, timeout=120
        )
        usage = getattr(self.engine, "usage", {}) or {}
        self.persona_calls.append({
            "ms": int((time.monotonic() - t0) * 1000),
            "in": usage.get("input_tokens"),
            "out": usage.get("output_tokens"),
        })
        return result.answer

    def make_profile(self) -> LearningGoal:
        """The synthetic developer profile and its single learning goal; returns the goal."""
        User = get_user_model()
        User.objects.filter(username=USERNAME).delete()
        user = User.objects.create_user(USERNAME, password=None)
        profile = LearnerProfile.objects.create(
            user=user,
            current_role="Senior backend engineer (TypeScript / Node.js)",
            years_experience=9,
            experience_summary=(
                "Builds REST APIs and event-driven services in Node.js/TypeScript (Express, NestJS), "
                "PostgreSQL, Docker and AWS (ECS, Lambda, SQS). No production Go."
            ),
            preferences="Learn by building.",
        )
        goal = LearningGoal.objects.create(
            profile=profile,
            name="Go",
            goal_type=LearningGoal.GoalType.NEW_STACK,
            goal="Learn Go for backend work.",
            weekly_hours=6,
        )
        goal.target_skills.set([Skill.objects.get(official_id=52)])
        for official_id, level, years in DECLARED:
            DeclaredSkill.objects.create(
                profile=profile, skill=Skill.objects.get(official_id=official_id), level=level, years=years
            )
        return goal

    def write(self, name: str, text: str):
        (self.out / name).write_text(text.rstrip() + "\n")

    # --- formatters -------------------------------------------------------------

    def profile_md(self, g: LearningGoal) -> str:
        p = g.profile
        skills = "\n".join(
            f"| {d.skill.name} | {'official #' + str(d.skill.official_id) if d.skill.is_official else 'extended'} | "
            f"{d.get_level_display()} | {d.years} |"
            for d in p.skills.select_related("skill")
        )
        return f"""# Initial profile (synthetic)

- **Role:** {p.current_role} · {p.years_experience} years
- **Experience:** {p.experience_summary}
- **Preferences:** {p.preferences}
- **Learning goal:** {g.name} ({g.get_goal_type_display()})
- **Goal (deliberately short, to exercise the interview):** {g.goal}
- **Target skills:** {', '.join(s.name for s in g.target_skills.all())}
- **Hours/week:** {g.weekly_hours}

| Declared skill | Graph | Level | Years |
|---|---|---|---|
{skills}
"""

    def interview_md(self, interview, profile) -> str:
        lines = [
            "# Interview",
            "",
            "_Interviewer: SkillForge AI. Learner answers: written by the model playing the synthetic persona._",
            "",
        ]
        for t in interview.turns:
            if t["role"] == "interviewer":
                lines += [f"**Q:** {t['text']}", f"_Why:_ {t['why']}", f"_Suggested answers:_ {', '.join(t.get('suggestions') or []) or '-'}", ""]
            else:
                lines += [f"**A:** {t['text']}", ""]
        lines += [
            f"Questions asked: {interview.questions_asked} (cap {interview.MAX_QUESTIONS})",
            f"Suggested granularity: {interview.suggested_granularity}",
            "",
            "## Open assumptions at the end",
            *[f"- {a}" for a in interview.open_assumptions],
            "",
            "## Briefing (saved unedited)",
            "",
            profile.briefing,
        ]
        return "\n".join(lines)

    def gap_md(self, analysis) -> str:
        lines = [
            "# Gap analysis",
            "",
            f"**Interpretation:** {analysis.goal_interpretation}",
            "",
            f"**Summary:** {analysis.summary}",
            "",
            "| Skill | Key | Status | Importance | Transfers from | Rationale | Transfer note |",
            "|---|---|---|---|---|---|---|",
        ]
        for r in analysis.required.select_related("skill").prefetch_related("transfers_from"):
            lines.append(
                f"| {r.skill.name} | `{r.skill.key}` | {r.status} | {r.importance} | "
                f"{', '.join(s.name for s in r.transfers_from.all()) or '-'} | {r.rationale} | {r.transfer_note or '-'} |"
            )
        lines += ["", "## Contextual prerequisites", ""]
        lines += [f"- {p.skill.name} ← after {p.requires.name}" for p in analysis.prerequisites.select_related("skill", "requires")] or ["- none"]
        return "\n".join(lines)

    def path_md(self, path, profile) -> str:
        est = paths.estimate(path.steps.all(), profile.weekly_hours)
        lines = [
            f"# Learning path: {path.title}",
            "",
            path.overview,
            "",
            f"**Total effort:** {est.total_hours} h · **Duration estimate:** {est.weeks_low}–{est.weeks_high} weeks at {est.weekly_hours} h/week (computed by code)",
            "",
        ]
        required = list(path.analysis.required.select_related("skill"))
        taught = {k.pk for s in path.steps.prefetch_related("skills") for k in s.skills.all()}
        uncovered = [r.skill.name for r in required if r.status != "known" and r.skill_id not in taught]
        lines += [
            "## Shape (computed by code)",
            "",
            f"- Modules: {path.modules.count()} · steps: {path.steps.count()} · "
            f"kinds: {', '.join(f'{k} {n}' for k, n in sorted(__import__('collections').Counter(path.steps.values_list('kind', flat=True)).items()))}",
            f"- Required skills: {len(required)} ({sum(r.status == 'gap' for r in required)} gap, "
            f"{sum(r.status == 'transferable' for r in required)} transferable, {sum(r.status == 'known' for r in required)} known)",
            f"- Gap/transferable skills not taught by any step: {', '.join(uncovered) or 'none'}",
            "",
        ]
        for module in path.modules.all():
            lines += [f"## Module {module.order + 1}: {module.title}", "", module.objective, ""]
            for s in module.steps.prefetch_related("skills", "prerequisites"):
                lines += [
                    f"### {s.order + 1}. {s.title}  `{s.key}` · {s.kind} · {s.effort_hours} h",
                    f"- **Objective:** {s.objective}",
                    f"- **Skills:** {', '.join(k.name for k in s.skills.all())}",
                    f"- **Prerequisites:** {', '.join(p.key for p in s.prerequisites.all()) or '-'}",
                    f"- **Why:** {s.rationale}",
                    f"- **Outcome:** {s.outcome}",
                    f"- **Practice:** {s.practice}",
                    "- **Completion criteria:**",
                    *[f"  - {c}" for c in s.completion_criteria],
                    "",
                ]
        return "\n".join(lines)

    def lesson_md(self, step, lesson) -> str:
        return "\n".join([
            f"<!-- Step: {step.title} ({step.key}) · lesson v{lesson.version} · model {lesson.model} · prompt v{lesson.prompt_version} -->",
            f"# {step.title}",
            "",
            f"> **Central question:** {lesson.central_question}",
            "",
            lesson.content_markdown,
        ])

    def exercises_md(self, step, exercises) -> str:
        lines = [f"# Exercises for “{step.title}”", ""]
        for i, ex in enumerate(exercises, 1):
            lines += [
                f"## {i}. {ex.title} ({ex.get_kind_display()}){' — targets: ' + ex.focus if ex.focus else ''}",
                "",
                ex.prompt_markdown,
                "",
                "**Criteria:**",
                *[f"- {c}" for c in ex.criteria],
                "",
                f"**Hint:** {ex.hint}",
                "",
                "<details><summary>Reference answer</summary>",
                "",
                ex.reference_answer,
                "",
                "</details>",
                "",
            ]
        return "\n".join(lines)

    def assessment_md(self, exercise, attempt) -> str:
        lines = [
            "# Assessment",
            "",
            f"- **Exercise:** {exercise.title}",
            f"- **Condition (decided by the server):** {attempt.get_condition_display()}",
            f"- **Verdict:** {attempt.get_verdict_display()}",
            f"- **Misconception:** {attempt.misconception or '-'}",
            "",
            "| Criterion | Result | Evidence |",
            "|---|---|---|",
            *[f"| {c['criterion']} | {c['result']} | {c['evidence']} |" for c in attempt.criteria_results],
            "",
            "## Feedback",
            "",
            attempt.feedback,
        ]
        return "\n".join(lines)

    def state_md(self, when, states, path) -> str:
        summary = state.summary(states)
        rec = state.recommendation(states, path)
        lines = [
            f"# Learning state {when}",
            "",
            "Counts over skills to learn: " + ", ".join(f"{k} {v}" for k, v in summary.items()),
            "",
            f"**Recommended next:** {rec['step'].title} — {rec['why']}" if rec else "**Recommended next:** none",
            "",
            "| Skill | Classification | Furthest stage | Basis | Difficulties |",
            "|---|---|---|---|---|",
        ]
        for s in states:
            lines.append(
                f"| {s.skill.name} | {s.required.status} | {s.stage_label} | "
                f"{s.evidence.get(s.stage, '-') if s.stage else '-'} | {'; '.join(s.difficulties) or '-'} |"
            )
        return "\n".join(lines)

    def calls_md(self) -> str:
        runs = AIRun.objects.filter(created_at__gte=self.started).order_by("created_at")
        lines = [
            "# AI calls in this run",
            "",
            "Product agent tasks (from AIRun; tokens summed over attempts of each task):",
            "",
            "| Task | Prompt | Model | Status | Attempts | Duration | Input tok | Output tok | Output mode | Failure |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        tin = tout = 0
        for r in runs:
            tin += r.input_tokens or 0
            tout += r.output_tokens or 0
            lines.append(
                f"| {r.task} | v{r.prompt_version} | {r.model} | {r.status} | {r.attempts} | {r.duration_ms / 1000:.1f} s | "
                f"{r.input_tokens or '-'} | {r.output_tokens or '-'} | {r.output_mode or '-'} | "
                f"{(r.failure_kind + ': ' + r.failure_detail) if r.failure_kind else '-'} |"
            )
        pin = sum(c["in"] or 0 for c in self.persona_calls)
        pout = sum(c["out"] or 0 for c in self.persona_calls)
        lines += [
            "",
            f"Totals (product tasks): {runs.count()} tasks, input {tin} tokens, output {tout} tokens, "
            f"{sum(r.duration_ms for r in runs) / 1000:.0f} s.",
            "",
            f"Test-harness persona calls (not product features): {len(self.persona_calls)} calls, "
            f"input {pin}, output {pout}, {sum(c['ms'] for c in self.persona_calls) / 1000:.0f} s.",
            "",
            "## Failures",
            "",
            *([f"- {f}" for f in self.failures] or ["- none at scenario level (see Status/Failure columns for retries)"]),
        ]
        return "\n".join(lines)
