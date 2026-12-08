"""Learning State: what the evidence says, per required skill. Pure code, no AI.

Stages are cumulative but each one names its basis, so the learner can see
*why* a skill is where it is. No percentages are invented.
"""

from dataclasses import dataclass, field

from learning.models import Adaptation, Attempt, Exercise, Lesson
from planning.models import GapAnalysis, LearningPath, RequiredSkill, Step

STAGES = [
    ("declared", "Declared"),
    ("studied", "Studied"),
    ("completed", "Activity completed"),
    ("understanding", "Understanding shown"),
    ("application", "Application analysed as text"),
    ("autonomy", "Unaided application analysed as text"),
]


@dataclass
class SkillState:
    required: RequiredSkill
    steps: list[Step] = field(default_factory=list)
    evidence: dict[str, str] = field(default_factory=dict)  # stage -> human-readable basis
    supported: list[str] = field(default_factory=list)  # correct answers given with help
    difficulties: list[str] = field(default_factory=list)
    unresolved: list[Exercise] = field(default_factory=list)  # last answer was not correct

    @property
    def skill(self):
        return self.required.skill

    @property
    def stage(self) -> str | None:
        reached = [key for key, _ in STAGES if key in self.evidence]
        return reached[-1] if reached else None

    @property
    def stage_label(self) -> str:
        return dict(STAGES).get(self.stage, "No evidence yet")

    @property
    def rows(self):
        return [(key, label, self.evidence.get(key)) for key, label in STAGES]


def compute(analysis: GapAnalysis, path: LearningPath | None) -> list[SkillState]:
    profile = analysis.goal.profile
    declared = {d.skill_id: d for d in profile.skills.all()}
    steps = list(path.steps.prefetch_related("skills")) if path else []
    lineage = {s.pk: s.lineage() for s in steps}
    all_step_ids = [x.pk for chain in lineage.values() for x in chain]
    lessons = set(Lesson.objects.filter(step_id__in=all_step_ids).values_list("step_id", flat=True))
    attempts = list(
        Attempt.objects.filter(exercise__step_id__in=all_step_ids)
        .select_related("exercise")
        .order_by("created_at")
    )
    last_verdict = {a.exercise_id: a.verdict for a in attempts}  # attempts are in time order
    open_adaptations = list(
        Adaptation.objects.filter(step_id__in=all_step_ids, status=Adaptation.Status.PROPOSED)
    )

    states = []
    for required in analysis.required.select_related("skill"):
        state = SkillState(required=required)
        if d := declared.get(required.skill_id):
            state.evidence["declared"] = f"You declared {d.get_level_display().lower()} level (self-reported)."
        for step in steps:
            if required.skill_id not in {k.pk for k in step.skills.all()}:
                continue
            state.steps.append(step)
            ids = {x.pk for x in lineage[step.pk]}
            if ids & lessons:
                state.evidence.setdefault("studied", f"Masterclass for “{step.title}”.")
            if step.is_done:
                state.evidence.setdefault("completed", f"You marked “{step.title}” done.")
            for a in attempts:
                if a.exercise.step_id not in ids:
                    continue
                when = f"{a.created_at:%b} {a.created_at.day}"
                title = a.exercise.title
                resolved = last_verdict[a.exercise_id] == Attempt.Verdict.CORRECT
                if a.verdict in (Attempt.Verdict.GAP, Attempt.Verdict.PARTIAL) and a.misconception and not resolved:
                    state.difficulties.append(f"{a.misconception} (“{title}”, {when})")
                if not resolved and a.exercise not in state.unresolved:
                    state.unresolved.append(a.exercise)
                if a.verdict != Attempt.Verdict.CORRECT or a.condition == Attempt.Condition.SOLUTION_SEEN:
                    continue
                unaided = a.condition == Attempt.Condition.INDEPENDENT
                basis = f"Correct {'unaided ' if unaided else ''}answer to “{title}” ({when})."
                if a.exercise.is_application:
                    state.evidence.setdefault("understanding", basis)
                    state.evidence.setdefault("application", basis)
                    if unaided:
                        state.evidence.setdefault("autonomy", basis)
                else:
                    state.evidence.setdefault("understanding", basis)
                if not unaided:
                    state.supported.append(f"“{title}” answered correctly {a.get_condition_display().lower()}.")
            for ad in open_adaptations:
                if ad.step_id in ids:
                    source = "from an interview, " if ad.interview_id else ""
                    state.difficulties.append(f"{ad.difficulty} — {source}suggestion waiting on “{step.title}”.")
        states.append(state)
    return states


def summary(states: list[SkillState]) -> dict:
    to_learn = [s for s in states if s.required.needs_learning]
    count = lambda stage: sum(1 for s in to_learn if stage in s.evidence)  # noqa: E731
    return {
        "to_learn": len(to_learn),
        "studied": count("studied"),
        "completed": count("completed"),
        "understanding": count("understanding"),
        "application": count("application"),
        "autonomy": count("autonomy"),
    }


def recommendation(states: list[SkillState], path: LearningPath | None) -> dict | None:
    """Next action with its reason, from evidence first, then plan order."""
    from planning.paths import next_step

    for s in states:
        for step in s.steps:
            waiting = Adaptation.objects.filter(step__in=step.lineage(), status=Adaptation.Status.PROPOSED).first()
            if waiting:
                source = "A technical interview" if waiting.interview_id else "An exercise"
                return {"step": step, "where": "practice",
                        "why": f"{source} showed difficulty with {s.skill.name}; a targeted suggestion is waiting."}
    for s in states:
        if s.unresolved:
            ex = s.unresolved[0]
            step = next((st for st in s.steps if ex.step_id in {x.pk for x in st.lineage()}), ex.step)
            return {"step": step, "where": "practice",
                    "why": f"Your last answer to “{ex.title}” did not yet show {s.skill.name}; "
                           "answer it again to show the difficulty is resolved."}
    for s in states:
        if s.required.needs_learning and "completed" in s.evidence and "understanding" not in s.evidence and s.steps:
            step = s.steps[0]
            if Exercise.objects.filter(step__in=step.lineage()).exists() or path:
                return {"step": step, "where": "practice",
                        "why": f"You completed “{step.title}” but no answer shows understanding of {s.skill.name} yet."}
    if path and (step := next_step(path)):
        return {"step": step, "where": "study", "why": "Next step in your plan whose prerequisites are done."}
    return None
