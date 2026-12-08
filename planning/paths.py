"""Learning paths: generation, validation, diffing, versioned application.

Every plan change follows the same route, whether it is the first plan or a
replan: proposal → validation → diff against the active plan → learner
confirmation → atomic application that carries compatible progress over.
"""

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from ai.engine import run_task
from ai.errors import ValidationFailed
from planning.gaps import current_analysis
from planning.graph import find_cycle
from planning.models import (
    GapAnalysis,
    LearningPath,
    PathModule,
    PathProposal,
    RequiredSkill,
    Source,
    Step,
)
from planning.schemas import ComposedPath, PathProposalSchema
from profiles.models import LearningGoal

MIN_STEP_HOURS, MAX_STEP_HOURS = 0.5, 40
MAX_TOTAL_HOURS = 400


def active_path(goal: LearningGoal) -> LearningPath | None:
    return goal.paths.filter(is_active=True).first()


# --- estimates (code, never the model) ---------------------------------------


@dataclass(frozen=True)
class Estimate:
    total_hours: Decimal
    remaining_hours: Decimal
    done_steps: int
    total_steps: int
    weekly_hours: Decimal
    weeks_low: int
    weeks_high: int

    @property
    def percent_steps(self) -> int:
        return round(100 * self.done_steps / self.total_steps) if self.total_steps else 0

    @property
    def percent_effort(self) -> int:
        if not self.total_hours:
            return 0
        return round(100 * (self.total_hours - self.remaining_hours) / self.total_hours)


def estimate(steps, weekly_hours) -> Estimate:
    """Effort sums and a duration range. Effort estimates are rough, so the range
    widens: -15% for focused weeks, +35% for real life (review, setbacks)."""
    steps = list(steps)
    weekly = Decimal(weekly_hours)
    total = sum((s.effort_hours for s in steps), Decimal(0))
    remaining = sum((s.effort_hours for s in steps if not s.is_done), Decimal(0))
    weeks = remaining / weekly if weekly else Decimal(0)

    def ceil(value: Decimal) -> int:
        return int(value.to_integral_value(rounding="ROUND_CEILING"))

    return Estimate(
        total_hours=total.quantize(Decimal("0.1"), ROUND_HALF_UP),
        remaining_hours=remaining.quantize(Decimal("0.1"), ROUND_HALF_UP),
        done_steps=sum(1 for s in steps if s.is_done),
        total_steps=len(steps),
        weekly_hours=weekly,
        weeks_low=ceil(weeks * Decimal("0.85")) if remaining else 0,
        weeks_high=ceil(weeks * Decimal("1.35")) if remaining else 0,
    )


def estimate_hours(total_hours, weekly_hours) -> tuple[int, int]:
    """Duration range in weeks for an effort total (used for proposals)."""
    weekly = Decimal(weekly_hours)
    weeks = Decimal(str(total_hours)) / weekly
    return (
        int((weeks * Decimal("0.85")).to_integral_value(rounding="ROUND_CEILING")),
        int((weeks * Decimal("1.35")).to_integral_value(rounding="ROUND_CEILING")),
    )


def next_step(path: LearningPath) -> Step | None:
    """First unfinished step, in order, whose prerequisites are all done."""
    steps = list(path.steps.prefetch_related("prerequisites"))
    for step in steps:
        if step.status == Step.Status.IN_PROGRESS:
            return step
    for step in steps:
        if not step.is_done and all(p.is_done for p in step.prerequisites.all()):
            return step
    return None


# --- planner input -------------------------------------------------------------


def _required_lines(analysis: GapAnalysis) -> list[str]:
    lines = []
    prereqs = {}
    for p in analysis.prerequisites.select_related("skill", "requires"):
        prereqs.setdefault(p.skill_id, []).append(p.requires.key)
    for r in analysis.required.select_related("skill").prefetch_related("transfers_from"):
        line = f"{r.skill.key} | {r.skill.name} | {r.status} | {r.importance} | {r.rationale}"
        if r.transfer_note:
            sources = ", ".join(s.name for s in r.transfers_from.all())
            line += f" | transfers from {sources}: {r.transfer_note}"
        if prereqs.get(r.skill_id):
            line += f" | after: {', '.join(prereqs[r.skill_id])}"
        lines.append(line)
    return lines


def build_path_input(goal: LearningGoal, analysis: GapAnalysis, base: LearningPath | None, reason: str) -> str:
    lines = [
        "## Learner",
        f"{goal.profile.current_role or 'Developer'} · {goal.profile.years_experience} years · {goal.weekly_hours} h/week",
        f"Goal: {goal.goal}",
        f"Preferences: {goal.all_preferences or 'none'} · Constraints: {goal.constraints or 'none'}",
        f"Granularity: {goal.get_granularity_display()}",
    ]
    if goal.briefing:
        lines += ["Briefing (confirmed by the learner):", goal.briefing]
    from career.jobs import (
        requirements_block,  # a goal may prepare for a job opportunity
    )

    lines += requirements_block(goal)
    from curriculum.diagnostic import (
        diagnostic_block,  # confirmed diagnostic: observed reasoning, not mastery
    )

    lines += diagnostic_block(goal)
    lines += ["", "## Required skills (ref | name | status | importance | rationale | transfer | prerequisites)"]
    lines += _required_lines(analysis)
    if base:
        lines += ["", "## Current plan (key | title | status | objective | difficulties)"]
        for step in base.steps.prefetch_related("notes"):
            difficulties = "; ".join(n.text for n in step.notes.all() if n.kind == "difficulty")
            lines.append(
                f"{step.key} | {step.title} | {step.status} | {step.objective} | {difficulties or '-'}"
            )
        lines += ["", f"## Why the plan is being updated\n{reason or 'The goal or the gap analysis changed.'}"]
        lines.append(
            "Keep the keys of steps that keep their meaning (especially done ones). "
            "Change only what the reason requires."
        )
    return "\n".join(lines)


# --- validation ------------------------------------------------------------------


def validate_path_proposal(proposal: PathProposalSchema, analysis: GapAnalysis, min_steps: int = 3,
                           max_total_hours: float = MAX_TOTAL_HOURS) -> None:
    required = {r.skill.key: r for r in analysis.required.select_related("skill")}
    problems: list[str] = []
    steps = [s for m in proposal.modules for s in m.steps]
    keys = [s.key for s in steps]
    position = {k: i for i, k in enumerate(keys)}

    if len(steps) < min_steps:
        problems.append(f"A plan needs at least {min_steps} steps.")
    for m in proposal.modules:
        if not m.steps:
            problems.append(f"Module '{m.title}' has no steps.")
    for dup in {k for k in keys if keys.count(k) > 1}:
        problems.append(f"Step key '{dup}' is used more than once.")
    titles = [s.title.strip().lower() for s in steps]
    for dup in {t for t in titles if titles.count(t) > 1}:
        problems.append(f"Step title '{dup}' is duplicated.")

    for s in steps:
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", s.key):
            problems.append(f"Step key '{s.key}' must be kebab-case.")
        if not (MIN_STEP_HOURS <= s.effort_hours <= MAX_STEP_HOURS):
            problems.append(f"{s.key}: effort {s.effort_hours} h is outside {MIN_STEP_HOURS}–{MAX_STEP_HOURS} h.")
        if not s.skills:
            problems.append(f"{s.key}: teaches no required skill.")
        for ref in s.skills:
            if ref not in required:
                problems.append(f"{s.key}: skill {ref} is not in the required skills.")
        if not s.completion_criteria:
            problems.append(f"{s.key}: has no completion criteria.")
        for p in s.prerequisites:
            if p not in position:
                problems.append(f"{s.key}: prerequisite '{p}' does not exist.")
            elif position[p] >= position[s.key]:
                problems.append(f"{s.key}: prerequisite '{p}' comes later in the plan.")

    cycle = find_cycle({s.key: [p for p in s.prerequisites if p in position] for s in steps})
    if cycle:
        problems.append(f"Step dependency cycle: {' -> '.join(cycle)}.")
    # Workshops and projects apply what earlier steps taught; they never introduce a skill.
    taught_before: set[str] = set()
    known = {k for k, r in required.items() if not r.needs_learning}
    for s in steps:
        if s.kind in ("workshop", "project", "review", "assessment"):
            new = [ref for ref in s.skills if ref in required and ref not in taught_before | known]
            if new:
                problems.append(
                    f"{s.key}: a {s.kind} cannot introduce {', '.join(new)}; "
                    "teach it in an earlier foundation step first."
                )
        taught_before.update(s.skills)
    taught = {ref for s in steps for ref in s.skills}
    for key, r in required.items():
        if r.needs_learning and r.importance == RequiredSkill.Importance.CORE and key not in taught:
            problems.append(f"Core skill {key} ({r.skill.name}) is not covered by any step.")
    if sum(s.effort_hours for s in steps) > max_total_hours:
        problems.append(f"Total effort exceeds {max_total_hours} h; scope the plan to the goal.")
    if problems:
        raise ValidationFailed(problems)


# --- diff against the active plan ---------------------------------------------------


def _norm(text: str) -> str:
    return " ".join(text.lower().split())


def diff_against(base: LearningPath | None, proposal: PathProposalSchema) -> dict:
    """Classify proposed steps as kept / changed / added and list removed ones.

    A reused key keeps its progress when the objective and criteria are equal,
    or when the planner declares the same meaning *and* the taught skills are
    unchanged. Otherwise a done step is flagged for re-check, not carried over.
    """
    old = {s.key: s for s in base.steps.prefetch_related("skills")} if base else {}
    items, seen = [], set()
    for module in proposal.modules:
        for s in module.steps:
            entry = {"key": s.key, "title": s.title}
            previous = old.get(s.key)
            if not previous:
                entry["change"] = "added"
            else:
                seen.add(s.key)
                same_text = _norm(previous.objective) == _norm(s.objective) and [
                    _norm(c) for c in previous.completion_criteria
                ] == [_norm(c) for c in s.completion_criteria]
                same_skills = {k.key for k in previous.skills.all()} == set(s.skills)
                if same_text or (s.same_meaning_as_current and same_skills):
                    entry["change"] = "kept"
                    entry["progress"] = previous.status
                    # Only news worth reading: a rename, or a step with progress that moved.
                    if previous.title != s.title:
                        entry["note"] = "renamed, progress kept"
                    elif previous.order != len(items) and previous.status != Step.Status.TODO:
                        entry["note"] = "moved, progress kept"
                else:
                    entry["change"] = "changed"
                    entry["progress"] = "todo"
                    entry["was"] = previous.status
                    entry["note"] = (
                        "objective changed: previous completion kept in history, needs a new check"
                        if previous.is_done
                        else "objective changed"
                    )
            items.append(entry)
    removed = [
        {"key": k, "title": s.title, "was": s.status} for k, s in old.items() if k not in seen
    ]
    counts = {c: sum(1 for i in items if i["change"] == c) for c in ("kept", "changed", "added")}
    counts["removed"] = len(removed)
    counts["progress_kept"] = sum(1 for i in items if i.get("progress") == "done")
    return {"steps": items, "removed": removed, "counts": counts}


# --- proposals ------------------------------------------------------------------------


@transaction.atomic
def store_proposal(goal, analysis, base, proposal: PathProposalSchema, source, reason) -> PathProposal:
    goal.proposals.filter(applied_at__isnull=True, discarded_at__isnull=True).update(
        discarded_at=timezone.now()
    )
    return PathProposal.objects.create(
        goal=goal,
        base_path=base,
        analysis=analysis,
        source=source,
        reason=reason,
        payload=proposal.model_dump(),
        diff=diff_against(base, proposal),
    )


def propose_with_ai(goal: LearningGoal, reason: str = "") -> PathProposal:
    """Raises AIError; nothing is stored on failure."""
    analysis = current_analysis(goal)
    base = active_path(goal)
    proposal = run_task(
        "learning_path",
        input=build_path_input(goal, analysis, base, reason),
        timeout=300,
        schema=PathProposalSchema,
        user=goal.user,
        validate=lambda p: validate_path_proposal(p, analysis),
    )
    return store_proposal(goal, analysis, base, proposal, Source.AI, reason)


FALLBACK_HOURS = {"gap": 6.0, "transferable": 3.0}


def propose_with_graph(goal: LearningGoal, reason: str = "") -> PathProposal:
    """Deterministic plan: one foundation step per skill to learn, prerequisites first."""
    analysis = current_analysis(goal)
    base = active_path(goal)
    rows = [r for r in analysis.required.select_related("skill") if r.needs_learning]
    deps = {r.skill.key: [] for r in rows}
    for p in analysis.prerequisites.select_related("skill", "requires"):
        if p.skill.key in deps and p.requires.key in deps:
            deps[p.skill.key].append(p.requires.key)
    ordered: list[str] = []

    def place(key, trail=()):
        if key in ordered or key in trail:
            return
        for dep in deps[key]:
            place(dep, (*trail, key))
        ordered.append(key)

    for r in rows:
        place(r.skill.key)
    by_key = {r.skill.key: r for r in rows}
    steps = []
    for key in ordered:
        r = by_key[key]
        transfer = f" Build on what you know: {r.transfer_note}" if r.transfer_note else ""
        steps.append(
            {
                "key": slugify(f"learn-{r.skill.name}")[:80] or f"learn-{key}",
                "title": f"{'Bridge into' if r.status == 'transferable' else 'Learn'} {r.skill.name}",
                "kind": "foundation",
                "objective": f"Understand and apply the essentials of {r.skill.name} needed for your goal.",
                "skills": [key],
                "rationale": f"{r.rationale}{transfer}",
                "prerequisites": [slugify(f"learn-{by_key[d].skill.name}")[:80] for d in deps[key]],
                "effort_hours": FALLBACK_HOURS[r.status],
                "outcome": f"You can use {r.skill.name} in a small, working example.",
                "practice": f"Build a small exercise that uses {r.skill.name} in the context of your goal.",
                "completion_criteria": [
                    f"Explain the core ideas of {r.skill.name} in your own words",
                    f"Complete a small working example that uses {r.skill.name}",
                ],
                "same_meaning_as_current": False,
            }
        )
    if not steps:
        raise ValidationFailed(["The gap analysis has nothing to learn."])
    proposal = PathProposalSchema(
        title=f"Path to: {goal.goal[:120]}",
        overview=(
            "Built from the skill graph without AI: one step per skill to learn, prerequisites "
            "first, fixed effort estimates. Regenerate with AI for a personalized sequence."
        ),
        modules=[{"title": "Skills to learn", "objective": "Cover each gap from the analysis.", "steps": steps}],
    )
    validate_path_proposal(proposal, analysis, min_steps=1)
    return store_proposal(goal, analysis, base, proposal, Source.FALLBACK, reason)


@transaction.atomic
def apply_proposal(proposal: PathProposal) -> LearningPath:
    """Create the next plan version and carry compatible progress over."""
    proposal = PathProposal.objects.select_for_update().get(pk=proposal.pk)
    if not proposal.is_open:
        raise ValueError("This proposal was already applied or discarded.")
    goal = proposal.goal
    base = active_path(goal)
    if base and proposal.base_path_id != base.pk:
        raise ValueError("The plan changed since this proposal was made. Generate a new one.")
    schema = (ComposedPath if proposal.curriculum_map_id else PathProposalSchema).model_validate(proposal.payload)
    old_steps = {s.key: s for s in base.steps.all()} if base else {}
    decisions = {i["key"]: i for i in proposal.diff["steps"]}
    skills = {r.skill.key: r.skill for r in proposal.analysis.required.select_related("skill")}

    if base:
        base.is_active = False
        base.save(update_fields=["is_active"])
    if goal.status == goal.Status.PLANNING:
        goal.status = goal.Status.IN_PROGRESS
        goal.save(update_fields=["status", "updated_at"])
    path = LearningPath.objects.create(
        goal=goal,
        analysis=proposal.analysis,
        version=(base.version + 1) if base else 1,
        source=proposal.source,
        title=schema.title,
        overview=schema.overview,
        change_reason=proposal.reason,
    )
    created: dict[str, Step] = {}
    order = 0
    for m_index, m in enumerate(schema.modules):
        module = PathModule.objects.create(path=path, order=m_index, title=m.title, objective=m.objective)
        for s in m.steps:
            decision = decisions.get(s.key, {"change": "added"})
            previous = old_steps.get(s.key)
            step = Step.objects.create(
                path=path,
                module=module,
                key=s.key,
                order=order,
                kind=s.kind,
                title=s.title,
                objective=s.objective,
                rationale=s.rationale,
                outcome=s.outcome,
                practice=s.practice,
                completion_criteria=s.completion_criteria,
                central_question=getattr(s, "central_question", ""),
                autonomy=getattr(s, "autonomy", ""),
                deliverables=getattr(s, "deliverables", []),
                effort_hours=Decimal(str(s.effort_hours)),
                # Only an equivalent step inherits history (progress, lessons, evidence).
                carried_from=previous if decision["change"] == "kept" else None,
            )
            if decision["change"] == "kept" and previous:
                step.status = previous.status
                step.started_at, step.completed_at = previous.started_at, previous.completed_at
            elif decision["change"] == "changed" and previous and previous.is_done:
                step.needs_recheck = True
            step.save()
            step.skills.set([skills[ref] for ref in s.skills if ref in skills])
            created[s.key] = step
            order += 1
    for m in schema.modules:
        for s in m.steps:
            created[s.key].prerequisites.set([created[p] for p in s.prerequisites])
    proposal.applied_at = timezone.now()
    proposal.save(update_fields=["applied_at"])
    return path


def discard_proposal(proposal: PathProposal) -> None:
    proposal.discarded_at = timezone.now()
    proposal.save(update_fields=["discarded_at"])


# --- progress -----------------------------------------------------------------------


@transaction.atomic
def set_status(step: Step, status: str) -> None:
    step.status = status
    now = timezone.now()
    if status == Step.Status.IN_PROGRESS and not step.started_at:
        step.started_at = now
    if status == Step.Status.DONE:
        step.completed_at = now
        step.needs_recheck = False
    elif step.completed_at and status != Step.Status.DONE:
        step.completed_at = None
    step.save()
