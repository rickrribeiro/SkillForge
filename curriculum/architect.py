"""Curriculum Architect: the map of a long formation (objective, knowledge, competencies, phases,
milestones, cumulative project), without the detailed steps.

Knowledge ids (K…) are the only currency between phases: a phase receives knowledge, never another
phase's steps, so each phase can be expanded, regenerated or reused on its own. Code checks every
reference, cycle, priority and coverage rule before a map can be shown for approval.
"""

from django.db import transaction
from django.utils import timezone

from ai.engine import get_engine, load_prompt, run_task
from ai.errors import ValidationFailed
from curriculum.models import CurriculumMap
from curriculum.schemas import CurriculumMapDraft
from planning.gaps import current_analysis
from planning.graph import find_cycle
from planning.paths import _required_lines

PRIORITY = {"essential": 3, "recommended": 2, "optional": 1}


def recommend_mode(goal) -> tuple[str, list[str]]:
    """Direct or hierarchical, with the reasons. Weekly hours never enter: they change duration, not scope."""
    analysis = current_analysis(goal)
    if not analysis:
        return "direct", ["Run the gap analysis first: the recommendation reads its breadth and dependencies."]
    to_learn = [r for r in analysis.required.all() if r.needs_learning]
    prereqs = {}
    for p in analysis.prerequisites.all():
        prereqs.setdefault(p.skill_id, []).append(p.requires_id)

    def depth(skill_id, seen=()):
        if skill_id in seen:
            return 0
        return 1 + max((depth(r, (*seen, skill_id)) for r in prereqs.get(skill_id, [])), default=0)

    longest = max((depth(r.skill_id) for r in to_learn), default=0)
    reasons, score = [], 0
    if len(to_learn) >= 12:
        score += 2
        reasons.append(f"Breadth: {len(to_learn)} skills to learn, too many for one call to specify in depth.")
    elif len(to_learn) >= 7:
        score += 1
        reasons.append(f"Breadth: {len(to_learn)} skills to learn.")
    if longest >= 4:
        score += 1
        reasons.append(f"Dependencies: a prerequisite chain {longest} skills deep.")
    if goal.goal_type in ("new_role", "specialization"):
        score += 1
        reasons.append(f"Depth: a {goal.get_goal_type_display().lower()} goal usually needs cumulative projects and an independent final activity.")
    if score >= 2:
        return "hierarchical", reasons
    return "direct", reasons or ["A bounded goal: one plan can specify every step well."]


# --- input --------------------------------------------------------------------------------


def map_input(goal, analysis, base: CurriculumMap | None = None, request: str = "") -> str:
    from career.jobs import requirements_block
    from curriculum.diagnostic import diagnostic_block

    profile = goal.profile
    lines = [
        "## Learner",
        f"{profile.current_role or 'Developer'} · {profile.years_experience} years · {goal.weekly_hours} h/week (duration only, never scope)",
        f"Experience: {profile.experience_summary or 'not given'}",
        f"Goal ({goal.get_goal_type_display()}): {goal.goal}",
        f"Preferences: {goal.all_preferences or 'none'} · Constraints: {goal.constraints or 'none'}",
        f"Granularity: {goal.get_granularity_display()}",
    ]
    if goal.briefing:
        lines += ["Briefing (confirmed by the learner):", goal.briefing]
    lines += requirements_block(goal) + diagnostic_block(goal)
    lines += ["", "## Required skills (ref | name | status | importance | rationale | transfer | prerequisites)"]
    lines += _required_lines(analysis)
    if base:
        lines += ["", "## Current map (keep every id and everything the request does not touch)", base.content_json()]
        lines += ["", "## Requested adjustment", request]
    return "\n".join(lines)


# --- validation ---------------------------------------------------------------------------


def map_problems(m: CurriculumMapDraft, required_refs: set[str], core_to_learn: set[str]) -> list[str]:
    problems: list[str] = []
    K = {k.id: k for k in m.knowledge}
    C = {c.id: c for c in m.competencies}
    P = {p.id: p for p in m.phases}
    M = {x.id: x for x in m.milestones}
    order = {p.id: i for i, p in enumerate(m.phases)}

    for label, items in (("knowledge", m.knowledge), ("competency", m.competencies), ("phase", m.phases), ("milestone", m.milestones)):
        ids = [i.id for i in items]
        for dup in {i for i in ids if ids.count(i) > 1}:
            problems.append(f"Duplicate {label} id {dup}.")
    if not m.phases:
        problems.append("The map has no phases.")

    # knowledge
    for k in m.knowledge:
        if k.skill_ref not in required_refs:
            problems.append(f"{k.id}: skill_ref {k.skill_ref} is not a required skill of the gap analysis.")
        for d in k.depends_on:
            dep = K.get(d)
            if not dep:
                problems.append(f"{k.id} depends on unknown {d}.")
                continue
            if PRIORITY[dep.priority] < PRIORITY[k.priority]:
                problems.append(f"{k.id} ({k.priority}) depends on {d}, which is only {dep.priority}: raise {d} or lower {k.id}.")
            if dep.treatment == "present" and k.treatment in ("teach", "apply"):
                problems.append(f"{k.id} needs {d}, which is only presented: a presentation cannot carry a dependency; teach {d}.")
        for c in k.competencies:
            if c not in C:
                problems.append(f"{k.id} serves unknown competency {c}.")
    cycle = find_cycle({k.id: [d for d in k.depends_on if d in K] for k in m.knowledge})
    if cycle:
        problems.append(f"Knowledge dependency cycle: {' -> '.join(cycle)}.")
    covered_skills = {k.skill_ref for k in m.knowledge if k.priority == "essential" and k.treatment == "teach"}
    for ref in core_to_learn - covered_skills:
        problems.append(f"Core skill {ref} has no essential knowledge taught in depth.")

    # competencies
    for c in m.competencies:
        if not c.criteria:
            problems.append(f"{c.id} has no verifiable criteria.")
        missing = [k for k in c.knowledge if k not in K]
        if missing:
            problems.append(f"{c.id} needs unknown knowledge {', '.join(missing)}.")
        known = [K[k] for k in c.knowledge if k in K]
        if known and all(k.priority == "optional" for k in known):
            problems.append(f"{c.id} rests only on optional knowledge; mark what it needs essential or drop the competency.")
    developed = {c for p in m.phases for c in p.competencies}
    for c in C:
        if c not in developed:
            problems.append(f"Competency {c} is developed by no phase.")

    # phases: each K taught once; receives only from earlier phases; dependencies resolved
    taught_in: dict[str, str] = {}
    for p in m.phases:
        for d in p.depends_on:
            if d not in P:
                problems.append(f"{p.id} depends on unknown phase {d}.")
            elif order[d] >= order[p.id]:
                problems.append(f"{p.id} depends on {d}, which is not earlier.")
        for kid in p.teaches:
            if kid not in K:
                problems.append(f"{p.id} teaches unknown {kid}.")
            elif kid in taught_in:
                problems.append(f"{kid} is taught by both {taught_in[kid]} and {p.id}; one phase owns it, the other receives it.")
            else:
                taught_in[kid] = p.id
        for c in p.competencies:
            if c not in C:
                problems.append(f"{p.id} develops unknown {c}.")
        for x in p.milestones:
            if x not in M:
                problems.append(f"{p.id} lists unknown milestone {x}.")
    for kid in K:
        if kid not in taught_in:
            problems.append(f"{kid} ({K[kid].name}) is in the inventory but no phase teaches it.")

    def ancestors(pid, seen=None):
        seen = seen or set()
        for d in P[pid].depends_on if pid in P else []:
            if d in P and d not in seen:
                seen.add(d)
                ancestors(d, seen)
        return seen

    for p in m.phases:
        before = ancestors(p.id)
        for kid in p.receives:
            src = taught_in.get(kid)
            if not src:
                continue
            if order[src] >= order[p.id]:
                problems.append(f"{p.id} receives {kid}, but {src} teaches it later.")
            elif src not in before:
                problems.append(f"{p.id} receives {kid} from {src} without depending on {src}.")
        for kid in p.teaches:
            for d in K[kid].depends_on if kid in K else []:
                src = taught_in.get(d)
                if src and src != p.id and d not in p.receives:
                    problems.append(f"{p.id} teaches {kid}, which needs {d} from {src}: list {d} in {p.id}.receives.")
    cycle = find_cycle({p.id: [d for d in p.depends_on if d in P] for p in m.phases})
    if cycle:
        problems.append(f"Phase dependency cycle: {' -> '.join(cycle)}.")

    # milestones: a first milestone guides; only the final one closes the formation
    finals = [x for x in m.milestones if x.kind == "final"]
    if len(finals) != 1:
        problems.append("Exactly one milestone must be final (the goal itself); the others are intermediate.")
    elif m.phases and finals[0].phase != m.phases[-1].id:
        problems.append(f"The final milestone {finals[0].id} must be reached in the last phase, not in {finals[0].phase}.")
    for x in m.milestones:
        if x.phase not in P:
            problems.append(f"{x.id} is reached in unknown phase {x.phase}.")
            continue
        upto = {c for p in m.phases[: order[x.phase] + 1] for c in p.competencies}
        for c in x.demonstrates:
            if c not in upto:
                problems.append(f"{x.id} demonstrates {c}, which no phase up to {x.phase} develops.")
    if finals and set(finals[0].demonstrates) != set(C) and len(m.competencies) > 0:
        missing = sorted(set(C) - set(finals[0].demonstrates))
        if missing:
            problems.append(f"The final milestone does not demonstrate {', '.join(missing)}; the goal needs every competency.")
    return problems


def validate_map(analysis):
    required = {r.skill.key: r for r in analysis.required.select_related("skill")}
    core_to_learn = {k for k, r in required.items() if r.needs_learning and r.importance == "core"}

    def validate(m: CurriculumMapDraft) -> None:
        problems = map_problems(m, set(required), core_to_learn)
        if problems:
            raise ValidationFailed(problems)

    return validate


# --- generation -------------------------------------------------------------------------


def propose_map(goal, user, base: CurriculumMap | None = None, request: str = "") -> CurriculumMap:
    """Raises AIError; nothing is stored on failure. The active plan is untouched until a composed
    proposal is applied."""
    analysis = current_analysis(goal)
    if not analysis:
        raise ValueError("Run the gap analysis first.")
    draft = run_task("curriculum_map", input=map_input(goal, analysis, base, request), schema=CurriculumMapDraft,
                     user=user, validate=validate_map(analysis), timeout=600)
    with transaction.atomic():
        last = goal.curriculum_maps.order_by("-version").first()
        goal.curriculum_maps.filter(status=CurriculumMap.Status.PROPOSED).update(status=CurriculumMap.Status.SUPERSEDED)
        return CurriculumMap.objects.create(
            goal=goal, analysis=analysis, version=(last.version + 1) if last else 1, based_on=base,
            adjustment=request, content=draft.model_dump(), model=get_engine().model_name(),
            prompt_version=load_prompt("curriculum_map")[0],
        )


def approve(cmap: CurriculumMap) -> None:
    with transaction.atomic():
        cmap.goal.curriculum_maps.filter(status=CurriculumMap.Status.APPROVED).exclude(pk=cmap.pk).update(
            status=CurriculumMap.Status.SUPERSEDED)
        cmap.status = CurriculumMap.Status.APPROVED
        cmap.approved_at = timezone.now()
        cmap.save(update_fields=["status", "approved_at"])


def current_map(goal) -> CurriculumMap | None:
    return goal.curriculum_maps.exclude(status=CurriculumMap.Status.SUPERSEDED).first()
