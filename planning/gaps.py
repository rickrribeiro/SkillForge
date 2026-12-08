"""Gap analysis: AI proposal → deterministic validation → atomic persistence.

The deterministic fallback uses only the official graph, the goal and the profile, and
is always labelled as such.
"""

import re

from django.db import transaction
from django.utils import timezone

from ai.engine import run_task
from ai.errors import ValidationFailed
from catalog.models import Skill
from planning.graph import find_cycle
from planning.models import GapAnalysis, Prerequisite, RequiredSkill, Source
from planning.schemas import GapProposal
from profiles.models import DeclaredSkill, LearningGoal

NEW_PREFIX = "new:"
# Common ways people name graph skills in free text.
ALIASES = {"go": "Golang", "k8s": "Kubernetes", "postgres": "PostgreSQL", "node": "Node.js",
           "react": "React.js", "rest": "REST API", "ts": "TypeScript", "js": "JavaScript"}


# --- context for the Gap Analyst --------------------------------------------


def declared_ref(skill: Skill) -> str:
    return skill.key


def build_gap_input(goal: LearningGoal) -> str:
    declared = goal.profile.skills.select_related("skill")
    lines = [
        "## Learner",
        f"Role: {goal.profile.current_role or 'not given'} · {goal.profile.years_experience} years of experience",
        f"Experience: {goal.profile.experience_summary or 'not given'}",
        f"Goal type: {goal.get_goal_type_display()}",
        f"Goal: {goal.goal}",
        f"Target skills picked by the learner: {', '.join(s.name for s in goal.target_skills.all()) or 'none'}",
        f"Preferences: {goal.all_preferences or 'none'} · Constraints: {goal.constraints or 'none'}",
    ]
    if goal.briefing:
        lines += ["", "## Interview briefing (confirmed by the learner)", goal.briefing]
    from career.jobs import (
        requirements_block,  # a goal may prepare for a job opportunity
    )

    lines += requirements_block(goal)
    from curriculum.diagnostic import (
        diagnostic_block,  # confirmed diagnostic: observed reasoning, not mastery
    )

    lines += diagnostic_block(goal)
    lines += ["", "## Declared skills (ref | name | declared level | years) — self-reported, not demonstrated"]
    lines += [
        f"{declared_ref(d.skill)} | {d.skill.name} | {d.get_level_display()} | {d.years or '?'}"
        for d in declared
    ] or ["(none)"]
    lines += ["", "## Official skill graph (ref | name | category). Categories are NOT prerequisites."]
    for skill in Skill.objects.filter(kind=Skill.Kind.OFFICIAL).select_related("parent"):
        lines.append(f"{skill.key} | {skill.name} | {skill.parent.name if skill.parent else '-'}")
    return "\n".join(lines)


# --- validation -------------------------------------------------------------


def validate_gap_proposal(proposal: GapProposal, goal: LearningGoal) -> None:
    official = set(Skill.objects.filter(kind=Skill.Kind.OFFICIAL).values_list("key", flat=True))
    declared = {d.skill.key for d in goal.profile.skills.select_related("skill")}
    problems: list[str] = []
    refs = [s.ref for s in proposal.skills]

    if not proposal.skills:
        problems.append("The list of required skills is empty.")
    for dup in {r for r in refs if refs.count(r) > 1}:
        problems.append(f"Skill {dup} appears more than once.")
    names = [s.name.strip().lower() for s in proposal.skills]
    for dup in {n for n in names if names.count(n) > 1}:
        problems.append(f"Skill name '{dup}' appears more than once.")

    for s in proposal.skills:
        is_new = s.ref.startswith(NEW_PREFIX)
        if not is_new and s.ref not in official and s.ref not in declared:
            problems.append(f"{s.ref} ({s.name}) is not an official skill ref; use new:<name> for new knowledge.")
        if is_new and not s.ref.removeprefix(NEW_PREFIX).strip():
            problems.append("A new skill has an empty ref name.")
        if is_new and s.category_ref and s.category_ref not in official:
            problems.append(f"{s.ref}: category_ref {s.category_ref} is not an official skill.")
        if s.status == "known" and s.ref not in declared:
            problems.append(
                f"{s.ref} ({s.name}) is marked known but the learner did not declare it. "
                "Adjacent experience is not mastery: use transferable or gap."
            )
        if s.status == "transferable" and not s.transfers_from:
            problems.append(f"{s.ref} ({s.name}) is transferable but names no declared skill it transfers from.")
        for t in s.transfers_from:
            if t not in declared:
                problems.append(f"{s.ref}: transfers_from {t} is not one of the learner's declared skills.")
        for p in s.prerequisites:
            if p not in refs:
                problems.append(f"{s.ref}: prerequisite {p} is not in the required list.")
            if p == s.ref:
                problems.append(f"{s.ref} lists itself as a prerequisite.")

    if not any(s.status != "known" for s in proposal.skills):
        problems.append("Nothing left to learn: at least one skill must be a gap or transferable.")
    cycle = find_cycle({s.ref: [p for p in s.prerequisites if p in refs] for s in proposal.skills})
    if cycle:
        problems.append(f"Prerequisite cycle: {' -> '.join(cycle)}.")
    if problems:
        raise ValidationFailed(problems)


# --- persistence --------------------------------------------------------------


def _resolve(ref: str, name: str, category_ref: str | None, user) -> Skill:
    if not ref.startswith(NEW_PREFIX):
        return Skill.objects.visible_to(user).get(key=ref)
    existing = Skill.objects.visible_to(user).filter(name__iexact=name.strip()).first()
    if existing:
        return existing
    skill, _ = Skill.objects.get_or_create(
        key=Skill.extended_key(name),
        defaults={
            "name": name.strip(),
            "kind": Skill.Kind.EXTENDED,
            "origin": Skill.Origin.AI,
            "parent": Skill.objects.filter(key=category_ref).first() if category_ref else None,
        },
    )
    return skill


@transaction.atomic
def save_proposal(goal: LearningGoal, proposal: GapProposal, source: str) -> GapAnalysis:
    GapAnalysis.objects.filter(goal=goal, is_current=True).update(is_current=False)
    analysis = GapAnalysis.objects.create(
        goal=goal,
        source=source,
        goal_snapshot=goal.goal,
        goal_interpretation=proposal.goal_interpretation,
        summary=proposal.summary,
    )
    user = goal.user
    by_ref: dict[str, Skill] = {}
    for order, item in enumerate(proposal.skills):
        skill = _resolve(item.ref, item.name, item.category_ref, user)
        by_ref[item.ref] = skill
        required = RequiredSkill.objects.create(
            analysis=analysis,
            skill=skill,
            status=item.status,
            importance=item.importance,
            rationale=item.rationale,
            transfer_note=item.transfer_note,
            order=order,
        )
        required.transfers_from.set(Skill.objects.visible_to(user).filter(key__in=item.transfers_from))
    for item in proposal.skills:
        for ref in item.prerequisites:
            Prerequisite.objects.get_or_create(
                analysis=analysis, skill=by_ref[item.ref], requires=by_ref[ref]
            )
    return analysis


def analyze_with_ai(goal: LearningGoal) -> GapAnalysis:
    """Raises ai.errors.AIError on failure; the current analysis is left untouched."""
    proposal = run_task(
        "gap_analysis",
        input=build_gap_input(goal),
        timeout=300,
        schema=GapProposal,
        user=goal.user,
        validate=lambda p: validate_gap_proposal(p, goal),
    )
    return save_proposal(goal, proposal, Source.AI)


# --- deterministic fallback ---------------------------------------------------


def goal_skills_from_text(goal: str) -> list[Skill]:
    official = Skill.objects.filter(kind=Skill.Kind.OFFICIAL)
    by_name = {s.name.lower(): s for s in official}
    words = goal.lower()
    found = []
    for name, skill in by_name.items():
        if re.search(rf"(?<![\w.]){re.escape(name)}(?![\w])", words):
            found.append(skill)
    for alias, name in ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", words) and by_name[name.lower()] not in found:
            found.append(by_name[name.lower()])
    return found


class FallbackUnavailable(Exception):
    pass


def analyze_with_graph(goal: LearningGoal) -> GapAnalysis:
    """Gap analysis from the skill graph only: target skills vs declared skills."""
    targets = list(goal.target_skills.all()) or goal_skills_from_text(goal.goal)
    if not targets:
        raise FallbackUnavailable(
            "Pick at least one target skill for this goal so the skill graph can be used."
        )
    declared = {d.skill_id: d for d in goal.profile.skills.select_related("skill", "skill__parent")}
    items = []
    for skill in targets:
        if skill.pk in declared and declared[skill.pk].level >= DeclaredSkill.Level.INTERMEDIATE:
            items.append(
                dict(ref=skill.key, name=skill.name, category_ref=None, status="known", importance="core",
                     rationale="Named in your goal; you declared it at intermediate level or above.",
                     transfers_from=[skill.key], transfer_note="", prerequisites=[])
            )
            continue
        related = [
            d.skill for d in declared.values()
            if d.skill.parent_id and d.skill.parent_id in (skill.parent_id, skill.pk)
            or skill.parent_id == d.skill_id
        ]
        if related:
            items.append(
                dict(ref=skill.key, name=skill.name, category_ref=None, status="transferable",
                     importance="core",
                     rationale="Named in your goal.",
                     transfers_from=[r.key for r in related],
                     transfer_note=(
                         "Shares a skill-graph category with "
                         + ", ".join(r.name for r in related)
                         + ". Related experience helps, but it is not mastery."
                     ),
                     prerequisites=[])
            )
        else:
            items.append(
                dict(ref=skill.key, name=skill.name, category_ref=None, status="gap", importance="core",
                     rationale="Named in your goal and not in your declared skills.",
                     transfers_from=[], transfer_note="", prerequisites=[])
            )
    if all(i["status"] == "known" for i in items):
        raise FallbackUnavailable("Every target skill is already declared. Adjust your goal or targets.")
    proposal = GapProposal(
        goal_interpretation="Target skills taken from your learning goal (no AI).",
        summary=(
            "Generated from the official skill graph without AI. It cannot see finer knowledge "
            "inside a skill or pedagogical prerequisites; run the AI analysis when it is available."
        ),
        skills=items,
    )
    return save_proposal(goal, proposal, Source.FALLBACK)


# --- learner edits -------------------------------------------------------------


def current_analysis(goal: LearningGoal) -> GapAnalysis | None:
    return goal.analyses.filter(is_current=True).first()


@transaction.atomic
def confirm(analysis: GapAnalysis) -> None:
    analysis.confirmed_at = timezone.now()
    analysis.save(update_fields=["confirmed_at"])
