"""Optional adaptive interview: one AI call per turn, bounded, skippable."""

from dataclasses import dataclass

from django.db import transaction

from ai.engine import run_task
from ai.errors import ValidationFailed
from profiles.models import Interview, LearnerProfile
from profiles.schemas import InterviewStep


@dataclass(frozen=True)
class Recommendation:
    recommended: bool
    reasons: list[str]


def recommend(profile: LearnerProfile) -> Recommendation:
    """Deterministic gate: suggest the interview only when the profile leaves real ambiguity."""
    reasons = []
    if len(profile.goal.split()) < 12:
        reasons.append("your goal is short, so its scope is open to interpretation")
    if profile.goal_type in (LearnerProfile.GoalType.NEW_ROLE, LearnerProfile.GoalType.PROJECT):
        reasons.append("role and project goals depend on context the profile does not capture")
    if not profile.target_skills.exists():
        reasons.append("no target skills are selected")
    if not profile.experience_summary.strip():
        reasons.append("your experience summary is empty")
    return Recommendation(recommended=bool(reasons), reasons=reasons)


def _profile_block(profile: LearnerProfile) -> str:
    skills = ", ".join(
        f"{d.skill.name} ({d.get_level_display().lower()})" for d in profile.skills.select_related("skill")
    )
    return "\n".join([
        "## Saved profile",
        f"Role: {profile.current_role or 'not given'} · {profile.years_experience} years",
        f"Experience: {profile.experience_summary or 'not given'}",
        f"Declared skills (self-reported): {skills or 'none'}",
        f"Goal type: {profile.get_goal_type_display()}",
        f"Goal: {profile.goal}",
        f"Target skills: {', '.join(s.name for s in profile.target_skills.all()) or 'none'}",
        f"Hours per week: {profile.weekly_hours}",
        f"Preferences: {profile.preferences or 'none'} · Constraints: {profile.constraints or 'none'}",
    ])


def _transcript(interview: Interview) -> str:
    lines = ["## Conversation so far"]
    for t in interview.turns:
        if t["role"] == "interviewer":
            lines.append(f"Q: {t['text']}")
        else:
            lines.append("A: (skipped by the learner)" if t.get("skipped") else f"A: {t['text']}")
    return "\n".join(lines) if interview.turns else "## Conversation so far\n(none yet)"


def _validate(step: InterviewStep) -> None:
    problems = []
    if step.done and not step.briefing.strip():
        problems.append("done is true but the briefing is empty.")
    if not step.done and not step.question.strip():
        problems.append("done is false but there is no question.")
    if problems:
        raise ValidationFailed(problems)


def _advance(interview: Interview, finish_now: bool = False) -> Interview:
    finish_now = finish_now or interview.questions_asked >= Interview.MAX_QUESTIONS
    text = "\n\n".join([
        _profile_block(interview.profile),
        _transcript(interview),
        f"Questions asked: {interview.questions_asked} of at most {Interview.MAX_QUESTIONS}.",
        "FINISH NOW: write the briefing." if finish_now else "Ask the next question or finish.",
    ])
    step = run_task(
        "interview", input=text, schema=InterviewStep, user=interview.profile.user, validate=_validate
    )
    with transaction.atomic():
        if step.done or finish_now:
            interview.status = Interview.Status.FINISHED
            interview.briefing = step.briefing
            interview.suggested_granularity = step.granularity
        else:
            interview.turns.append({
                "role": "interviewer",
                "text": step.question,
                "why": step.why,
                "suggestions": step.suggested_answers[:4],
            })
        interview.open_assumptions = step.open_assumptions[:8]
        interview.save()
    return interview


def start(profile: LearnerProfile) -> Interview:
    """Raises AIError; the interview is saved only once the first question exists."""
    return _advance(Interview(profile=profile))


def answer(interview: Interview, text: str, skipped: bool = False) -> Interview:
    if not interview.pending_question:
        raise ValueError("There is no open question.")
    interview.turns.append({"role": "learner", "text": "" if skipped else text.strip(), "skipped": skipped})
    interview.save(update_fields=["turns", "updated_at"])
    return _advance(interview)


def retry(interview: Interview) -> Interview:
    return _advance(interview)


def finish(interview: Interview) -> Interview:
    return _advance(interview, finish_now=True)


def manual_briefing(interview: Interview) -> str:
    """Draft for writing the briefing by hand when the AI is unavailable."""
    lines = ["**Goal and scope**", "", "**Starting point**", "", "**Context and constraints**", "", "**How to teach**", ""]
    answered = []
    for q, a in zip(interview.turns[::2], interview.turns[1::2]):
        if not a.get("skipped"):
            answered.append(f"- {q['text']} — {a['text']}")
    if answered:
        lines += ["**Answers so far**", *answered]
    return "\n".join(lines)


@transaction.atomic
def save_briefing(interview: Interview, briefing: str, granularity: str) -> None:
    profile = interview.profile
    profile.briefing = briefing.strip()
    if granularity in LearnerProfile.Granularity.values:
        profile.granularity = granularity
    profile.save(update_fields=["briefing", "granularity", "updated_at"])
    interview.status = Interview.Status.SAVED
    interview.briefing = briefing.strip()
    interview.save(update_fields=["status", "briefing", "updated_at"])
