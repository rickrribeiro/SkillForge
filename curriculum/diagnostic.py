"""Optional diagnostic before planning: resolve the uncertainties that would change the plan.

A code gate recommends it (never requires it). One AI call chooses what is worth probing; the
same conductor loop as the technical interview asks adaptive questions under a diagnostic
contract; a separate call reads the transcript. Every finding quotes the learner, short answers
never become mastery, and the learner confirms or corrects the result before planning sees it.
"""

from django.db import transaction
from django.utils import timezone

from ai.engine import get_engine, load_prompt, run_task
from ai.errors import ValidationFailed
from career.interviews import (
    _transcript,
    competencies,
    end,
    finding_problems,
    quoted_in,
)
from career.jobs import exercise_evidence
from career.models import InterviewAssessment, InterviewSession
from catalog.models import Skill
from curriculum.schemas import DiagnosticPlan, DiagnosticResultDraft
from planning.gaps import NEW_PREFIX, _resolve, current_analysis
from profiles.models import DeclaredSkill

Status = InterviewSession.Status
MAX_TOPICS = 5
RECOMMENDATIONS = {
    "teach_from_fundamentals": "Teach from the fundamentals",
    "refresh_then_build": "Refresh quickly, then build on it",
    "build_on_it": "Build on it",
    "keep_conservative": "Keep conservative (not enough evidence)",
}


def diagnostics(goal):
    return goal.tech_interviews.filter(purpose=InterviewSession.Purpose.DIAGNOSTIC)


def latest(goal) -> InterviewSession | None:
    return diagnostics(goal).first()


def recommendation(goal) -> tuple[bool, str]:
    """Deterministic gate: worth offering only when the plan would build on unverified prior knowledge."""
    session = latest(goal)
    if session and hasattr(session, "assessment") and session.assessment.confirmed_at:
        return False, "Done: your confirmed diagnostic is part of the planning input."
    declared = list(goal.profile.skills.select_related("skill").filter(level__gte=DeclaredSkill.Level.INTERMEDIATE))
    analysis = current_analysis(goal)
    built_on = []
    if analysis:
        built_on = [r.skill.name for r in analysis.required.select_related("skill") if r.status in ("known", "transferable")]
    if built_on:
        names = ", ".join(built_on[:4]) + ("…" if len(built_on) > 4 else "")
        return True, (f"The plan would build on {len(built_on)} skill(s) you declared or that transfer ({names}). "
                      "A short diagnostic checks what they really cover before the plan relies on them.")
    if declared:
        return True, ("You declared intermediate or higher skills that may be adjacent to this goal. A short diagnostic "
                      "checks which parts carry over, instead of assuming they do.")
    return False, "Nothing you declared would let the plan skip ahead, so it starts from the basics; a diagnostic adds little."


# --- choosing what to probe -------------------------------------------------------------


def plan_input(goal) -> str:
    profile = goal.profile
    lines = [
        "## Learner (self-reported)",
        f"{profile.current_role or 'Developer'} · {profile.years_experience} years",
        f"Experience: {profile.experience_summary or 'not given'}",
        "",
        "## Goal",
        f"{goal.goal or goal.name} · type: {goal.get_goal_type_display()} · {goal.weekly_hours} h/week",
        f"Constraints: {goal.constraints or 'none'}",
    ]
    if goal.briefing:
        lines += ["Briefing (confirmed by the learner):", goal.briefing]
    lines += ["", "## Declared skills (ref | name | level | years) — self-reported"]
    declared = list(profile.skills.select_related("skill"))
    lines += [f"{d.skill.key} | {d.skill.name} | {d.get_level_display()} | {d.years or '?'}" for d in declared] or ["(none)"]
    analysis = current_analysis(goal)
    if analysis:
        lines += ["", "## Gap analysis (ref | name | status | transfer note)"]
        for r in analysis.required.select_related("skill"):
            lines.append(f"{r.skill.key} | {r.skill.name} | {r.status} | {r.transfer_note or '-'}")
    evidence = exercise_evidence(profile, {d.skill_id for d in declared})
    lines += ["", "## Assessed exercise evidence on declared skills"]
    lines += [f"- {Skill.objects.get(pk=pk).name}: {text}" for pk, text in evidence.items()] or ["(none)"]
    return "\n".join(lines)


def _valid_ref(ref: str, analysis_refs: set[str]) -> bool:
    if ref.startswith(NEW_PREFIX):
        return bool(ref[len(NEW_PREFIX):].strip())
    return ref in analysis_refs or Skill.objects.filter(key=ref).exists()


def validate_plan(goal):
    analysis = current_analysis(goal)
    refs = {r.skill.key for r in analysis.required.select_related("skill")} if analysis else set()

    def validate(plan: DiagnosticPlan) -> None:
        problems = []
        if plan.useful and not plan.topics:
            problems.append("A useful diagnostic needs at least one topic; otherwise set useful to false.")
        if not plan.useful and plan.topics:
            problems.append("useful is false, so topics must be empty.")
        if len(plan.topics) > MAX_TOPICS:
            problems.append(f"At most {MAX_TOPICS} topics: keep the ones that would change the plan most.")
        names = [t.competency.strip().lower() for t in plan.topics]
        for dup in {n for n in names if names.count(n) > 1}:
            problems.append(f"Topic '{dup}' is listed twice.")
        for t in plan.topics:
            if not _valid_ref(t.skill_ref, refs):
                problems.append(f"{t.skill_ref} ('{t.competency}') is not an official skill, a gap-analysis ref or new:<Name>.")
        if problems:
            raise ValidationFailed(problems)

    return validate


def propose(goal, user) -> InterviewSession:
    """Raises AIError; nothing is stored on failure. Replaces a diagnostic that was never started."""
    plan = run_task("diagnostic_plan", input=plan_input(goal), schema=DiagnosticPlan, user=user,
                    validate=validate_plan(goal), timeout=180)
    with transaction.atomic():
        diagnostics(goal).filter(status=Status.PLANNED).delete()
        return InterviewSession.objects.create(
            goal=goal, purpose=InterviewSession.Purpose.DIAGNOSTIC, objective=InterviewSession.Objective.DIAGNOSTIC,
            interview_type=InterviewSession.Type.FUNDAMENTALS, status=Status.PLANNED,
            plan=[t.model_dump() for t in plan.topics], plan_reason=plan.reason,
        )


def start(session: InterviewSession, user, chosen: list[int], minutes: int) -> None:
    """The learner keeps the topics they want; each becomes a competency of the session."""
    topics = [t for i, t in enumerate(session.plan) if i in chosen]
    if not topics:
        raise ValueError("Keep at least one topic, or skip the diagnostic.")
    skills = [_resolve(t["skill_ref"], t["competency"] if t["skill_ref"].startswith(NEW_PREFIX) else "", None, user)
              for t in topics]
    for t, s in zip(topics, skills, strict=True):
        t["skill_name"] = s.name
    session.plan = topics
    session.duration_minutes = min(max(minutes, 6), 18)
    session.status = Status.ACTIVE
    session.save(update_fields=["plan", "duration_minutes", "status"])
    session.skills.set(skills)


# --- conducting (the shared loop calls this for diagnostic sessions) ---------------------


def probe_input(session: InterviewSession) -> str:
    goal = session.goal
    lines = [
        "## Diagnostic before planning",
        f"Goal of the learner: {goal.goal or goal.name}",
        f"Learner: {goal.profile.current_role or 'Developer'} · {goal.profile.years_experience} years",
        "Competencies to cover: " + "; ".join(competencies(session)),
        "",
        "## What is uncertain (competency | uncertainty | what the plan would change | what is known)",
    ]
    for t in session.plan:
        lines.append(f"{t.get('skill_name', t['competency'])} | {t['uncertainty']} | {t['plan_impact']} | {t['known_basis']}")
    lines += [f"Question budget: {session.turns.count()} of {session.max_questions} used (follow-ups count).",
              "At most 2 follow-ups in a row on one competency."]
    return "\n".join(lines + _transcript(session))


# --- reading the answers ------------------------------------------------------------------


def assessment_input(session: InterviewSession) -> str:
    lines = probe_input(session).split("\n## Transcript so far")[0].splitlines()
    lines += ["", "## Conditions", "Typed answers, no hints given, short diagnostic before any lesson.",
              "The learner ended early." if session.ended_early else "The diagnostic ran to its end."]
    return "\n".join(lines + _transcript(session))


def validate_result(session: InterviewSession):
    names = {c.lower() for c in competencies(session)}
    turns = {t.order: t for t in session.turns.all()}
    tested = {t.competency.lower() for t in turns.values() if t.answered_at and not t.skipped}

    def validate(result: DiagnosticResultDraft) -> None:
        problems = []
        listed = {t.competency.strip().lower() for t in result.topics}
        for missing in names - listed:
            problems.append(f"Topic '{missing}' has no result; list every topic.")
        strengths = {f.competency.strip().lower() for f in result.findings if f.kind == "strength"}
        for t in result.topics:
            key = t.competency.strip().lower()
            if key not in names:
                problems.append(f"'{t.competency}' is not a topic of this diagnostic.")
            if key not in tested and t.coverage != "not_investigated":
                problems.append(f"No answered question probed '{t.competency}': its coverage is not_investigated.")
            if t.coverage == "not_investigated" and t.recommendation != "keep_conservative":
                problems.append(f"'{t.competency}' was not investigated: keep_conservative is the only safe recommendation.")
            if t.recommendation == "build_on_it" and (t.coverage != "investigated" or key not in strengths):
                problems.append(f"'{t.competency}': build_on_it needs a fully investigated topic and a quoted strength.")
        problems += finding_problems(result.findings, turns, names)
        if problems:
            raise ValidationFailed(problems)

    return validate


def assess(session: InterviewSession, user) -> InterviewAssessment:
    """Raises AIError. The result waits for the learner's confirmation before planning uses it."""
    if session.status == Status.ACTIVE:
        end(session, early=True)
    result = run_task("diagnostic_assessment", input=assessment_input(session), schema=DiagnosticResultDraft,
                      user=user, validate=validate_result(session), timeout=180)
    turns = {t.order: t for t in session.turns.all()}
    names = {c.lower(): c for c in competencies(session)}
    with transaction.atomic():
        InterviewAssessment.objects.filter(session=session).delete()
        assessment = InterviewAssessment.objects.create(
            session=session, summary=result.summary, limitations=result.limitations,
            competencies=[{**t.model_dump(), "competency": names.get(t.competency.strip().lower(), t.competency)}
                          for t in result.topics],
            findings=[{**f.model_dump(), "evidence_found": quoted_in(f.evidence, turns[f.turn].answer)}
                      for f in result.findings],
            model=get_engine().model_name(), prompt_version=load_prompt("diagnostic_assessment")[0],
        )
        session.status = Status.ASSESSED
        session.save(update_fields=["status"])
    return assessment


def confirm(assessment: InterviewAssessment, edits: dict[str, dict]) -> None:
    """The learner keeps or changes each recommendation and may add a note; nothing else changes."""
    clean = {}
    for name, edit in edits.items():
        rec = edit.get("recommendation")
        clean[name] = {"recommendation": rec if rec in RECOMMENDATIONS else "", "note": (edit.get("note") or "")[:400]}
    assessment.learner_edits = clean
    assessment.confirmed_at = timezone.now()
    assessment.save(update_fields=["learner_edits", "confirmed_at"])


def confirmed_topics(goal) -> list[dict]:
    session = diagnostics(goal).filter(status=Status.ASSESSED, assessment__confirmed_at__isnull=False).first()
    if not session:
        return []
    a = session.assessment
    rows = []
    for t in a.competencies:
        edit = a.learner_edits.get(t["competency"], {})
        rows.append({**t, "final": edit.get("recommendation") or t["recommendation"],
                     "changed": bool(edit.get("recommendation")) and edit["recommendation"] != t["recommendation"],
                     "note": edit.get("note", "")})
    return rows


def diagnostic_block(goal) -> list[str]:
    """Planning input lines from the confirmed diagnostic: observed reasoning, never mastery."""
    rows = confirmed_topics(goal)
    if not rows:
        return []
    lines = ["", "## Diagnostic before planning (confirmed by the learner). Short typed answers: observed reasoning "
             "and gaps, not mastery. Use it to decide where to start and what to reinforce; keep later assessments."]
    for t in rows:
        line = (f"- {t['competency']}: {t['coverage'].replace('_', ' ')}; declared: {t['declared']}; "
                f"observed: {t['observed'] or '-'}; gaps: {t['gaps'] or '-'}; still uncertain: {t['remaining_uncertainty'] or '-'}; "
                f"→ {RECOMMENDATIONS[t['final']]}")
        if t["changed"]:
            line += " (changed by the learner)"
        if t["note"]:
            line += f"; learner's note: {t['note']}"
        lines.append(line)
    return lines
