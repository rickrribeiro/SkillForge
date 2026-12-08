"""Career Readiness: observed preparation against the known requirements. Pure code, no AI.

Rows are the confirmed job requirements when the goal prepares for a job, otherwise the
goal's required skills. Each row keeps its sources apart: what was declared, what exercises
showed (the only practical evidence), what an interview showed (reasoning, not practice) and
what difficulties are open. It never says the learner is ready to be hired.
"""

from dataclasses import dataclass, field

from career.jobs import confirmed, exercise_evidence
from career.models import InterviewSession, JobOpportunity, JobRequirement
from learning import state as learning_state
from planning.models import GapAnalysis

PRACTICAL = ("understanding", "application", "autonomy")
# SkillForge never runs learner code, so no exercise is "verified application".
MODALITIES = {
    "understanding": "Understanding shown in an exercise",
    "application": "Application analysed as text (code not executed)",
    "autonomy": "Unaided application analysed as text (code not executed)",
}
CATEGORIES = [
    ("demonstrated", "Shown in exercises"),
    ("develop", "Needs development"),
    ("discussed", "Discussed in an interview only"),
    ("declared", "Declared only"),
    ("not_assessed", "Not assessed yet"),
]


@dataclass
class Row:
    name: str
    requirement: JobRequirement | None = None
    skill: object = None
    required: bool = True
    declared: str = ""
    exercise: str = ""  # basis of practical evidence
    exercise_stage: str = ""
    interview: dict | None = None  # {"level", "coverage", "session", "gaps"}
    difficulties: list[str] = field(default_factory=list)
    steps: list = field(default_factory=list)
    via: list = field(default_factory=list)  # goal competencies that train a job requirement
    unpractised: list[str] = field(default_factory=list)  # of those, the ones without exercise evidence
    category: str = "not_assessed"
    missing: str = ""
    action: tuple[str, str] | None = None  # (label, url)

    @property
    def category_label(self) -> str:
        return dict(CATEGORIES)[self.category]

    @property
    def modality(self) -> str:
        """What kind of evidence the exercises are. Nothing here is verified by execution."""
        return MODALITIES.get(self.exercise_stage, "")


def _interview_results(goal) -> dict[str, dict]:
    """Latest assessed interview result per competency name (lower case)."""
    results: dict[str, dict] = {}
    for session in goal.tech_interviews.filter(status=InterviewSession.Status.ASSESSED,
                                               purpose=InterviewSession.Purpose.INTERVIEW).select_related("assessment"):
        for c in session.assessment.competencies:
            key = c["competency"].lower()
            if key not in results and c["coverage"] != "not_assessed":
                results[key] = {**c, "session": session}
    return results


def _unpractised(row: Row) -> str:
    if len(row.unpractised) <= 2:
        return "Exercise evidence on: " + " and ".join(row.unpractised) + "."
    return f"Exercise evidence on {len(row.unpractised)} of the {len(row.via)} competencies that train it."


def _classify(row: Row) -> None:
    level = (row.interview or {}).get("level")
    if row.exercise and not row.unpractised:
        row.category = "demonstrated"
    elif row.exercise:
        row.category = "develop"  # part of what the requirement needs was practised, not all
    elif row.difficulties or level in ("insufficient", "developing"):
        row.category = "develop"
    elif level == "solid":
        row.category = "discussed"
    elif row.declared:
        row.category = "declared"
    missing = {
        "demonstrated": _unpractised(row) if row.unpractised
        else "Verified application: code or an artifact that was run or checked." if row.exercise_stage == "autonomy"
        else "Unaided application, then verified application.",
        "develop": "A correct exercise answer after the difficulty." if not row.unpractised else _unpractised(row),
        "discussed": "Practical evidence: an interview shows reasoning, not implementation.",
        "declared": "Any assessed evidence: a declaration is self-reported.",
        "not_assessed": "Any evidence: not studied, practised or discussed yet.",
    }
    row.missing = missing[row.category]


def _action(row: Row, goal) -> None:
    from django.urls import reverse

    step = next((s for s in row.steps if not s.is_done), row.steps[0] if row.steps else None)
    if row.category == "demonstrated" and row.exercise_stage == "autonomy":
        return
    if step and row.category in ("develop", "declared", "not_assessed", "discussed", "demonstrated"):
        label = {"develop": "Practise", "discussed": "Show it in practice", "demonstrated": "Apply it unaided"}.get(
            row.category, "Study and practise")
        row.action = (f"{label}: {step.title}", reverse("practice" if row.category != "not_assessed" else "study", args=[step.pk]))
    elif row.skill and row.category != "demonstrated":
        row.action = ("Include it in an interview", reverse("career_interview_new", args=[goal.pk]) + f"?skill={row.skill.name}")


def compute(goal) -> dict:
    analysis = GapAnalysis.objects.filter(goal=goal, is_current=True).first()
    path = goal.paths.filter(is_active=True).first()
    states = learning_state.compute(analysis, path) if analysis else []
    by_skill = {s.skill.pk: s for s in states}
    declared = {d.skill_id: d for d in goal.profile.skills.all()}
    interviews = _interview_results(goal)
    job = getattr(goal, "job", None)
    job = job if job and job.status == JobOpportunity.Status.CONFIRMED else None

    rows, other, professional = [], [], []
    if job:
        for r in confirmed(job):
            if r.kind == JobRequirement.Kind.BEHAVIORAL:
                other.append(r)
                continue
            if r.kind == JobRequirement.Kind.EXPERIENCE or r.professional:
                professional.append(Row(name=r.text, requirement=r, skill=r.skill, required=r.kind != JobRequirement.Kind.DESIRED,
                                        via=[s for s in r.related_skills.all() if s.pk in by_skill]))
                continue
            rows.append(Row(name=r.text, requirement=r, skill=r.skill, required=r.kind == JobRequirement.Kind.REQUIRED,
                            via=[s for s in r.related_skills.all() if s.pk in by_skill and s.pk != r.skill_id]))
    else:
        for s in states:
            rows.append(Row(name=s.skill.name, skill=s.skill, required=s.required.importance == "core"))

    cross_goal = exercise_evidence(goal.profile, {s.pk for r in rows + professional for s in [r.skill, *r.via] if s})
    for row in rows + professional:
        if not row.skill and not row.via:
            _classify(row)
            continue
        if row.skill and (d := declared.get(row.skill.pk)):
            row.declared = f"Declared {d.get_level_display().lower()} (self-reported)."
        # A job requirement is trained by its own skill and by the goal competencies the match linked
        # to it; it counts as demonstrated only when every one of them has exercise evidence.
        sources = ([row.skill] if row.skill else []) + row.via if row.via else [row.skill]
        found = []
        for skill in sources:
            evidence = ""
            if st := by_skill.get(skill.pk):
                row.steps += [s for s in st.steps if s not in row.steps]
                row.difficulties += list(st.difficulties)
                if st.stage in PRACTICAL:
                    evidence = st.evidence[st.stage]
                    row.exercise_stage = st.stage if not row.exercise_stage else min(
                        row.exercise_stage, st.stage, key=PRACTICAL.index)
            if not evidence and skill.pk in cross_goal:
                evidence, row.exercise_stage = cross_goal[skill.pk], row.exercise_stage or "understanding"
            if evidence:
                found.append(evidence)
            elif row.via and skill is not row.skill:
                row.unpractised.append(skill.name)
        row.exercise = " · ".join(found)
        results = [interviews[s.name.lower()] for s in sources if s.name.lower() in interviews]
        if results:  # the weakest interview result speaks for the requirement
            row.interview = min(results, key=lambda c: ["insufficient", "developing", "solid"].index(c["level"])
                                if c["level"] in ("insufficient", "developing", "solid") else 3)
        _classify(row)
        _action(row, goal)

    counts = {key: sum(1 for r in rows if r.category == key) for key, _ in CATEGORIES}
    required = [r for r in rows if r.required]
    return {
        "job": job,
        "rows": sorted(rows, key=lambda r: ([k for k, _ in CATEGORIES].index(r.category), not r.required)),
        "other": other,
        # Study prepares for these; only past work satisfies them. The status comes from the profile.
        "professional": professional,
        "counts": counts,
        "categories": CATEGORIES,
        "required_total": len(required),
        "required_with_evidence": sum(1 for r in required if r.exercise),
        "recommendation": learning_state.recommendation(states, path) if states else None,
        "has_analysis": bool(analysis),
    }
