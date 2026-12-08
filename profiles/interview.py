"""Optional adaptive interview: one AI call per turn, bounded, skippable."""

from dataclasses import dataclass

from django.db import transaction

from ai.engine import run_task
from ai.errors import ValidationFailed
from profiles.models import Interview, LearningGoal
from profiles.schemas import InterviewStep


@dataclass(frozen=True)
class Recommendation:
    recommended: bool
    reasons: list[str]


def recommend(goal: LearningGoal) -> Recommendation:
    """Deterministic gate: suggest the interview only when the goal leaves real ambiguity."""
    reasons = []
    if len(goal.goal.split()) < 12:
        reasons.append("your goal is short, so its scope is open to interpretation")
    if goal.goal_type in (LearningGoal.GoalType.NEW_ROLE, LearningGoal.GoalType.PROJECT):
        reasons.append("role and project goals depend on context the goal does not capture")
    if not goal.target_skills.exists():
        reasons.append("no target skills are selected")
    if not goal.profile.experience_summary.strip():
        reasons.append("your experience summary is empty")
    return Recommendation(recommended=bool(reasons), reasons=reasons)


def _goal_block(goal: LearningGoal) -> str:
    skills = ", ".join(
        f"{d.skill.name} ({d.get_level_display().lower()})" for d in goal.profile.skills.select_related("skill")
    )
    return "\n".join([
        "## Saved goal",
        f"Role: {goal.profile.current_role or 'not given'} · {goal.profile.years_experience} years",
        f"Experience: {goal.profile.experience_summary or 'not given'}",
        f"Declared skills (self-reported): {skills or 'none'}",
        f"Goal type: {goal.get_goal_type_display()}",
        f"Goal: {goal.goal}",
        f"Target skills: {', '.join(s.name for s in goal.target_skills.all()) or 'none'}",
        f"Hours per week: {goal.weekly_hours}",
        f"Preferences: {goal.all_preferences or 'none'} · Constraints: {goal.constraints or 'none'}",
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
        _goal_block(interview.goal),
        _transcript(interview),
        f"Questions asked: {interview.questions_asked} of at most {Interview.MAX_QUESTIONS}.",
        "FINISH NOW: write the briefing." if finish_now else "Ask the next question or finish.",
    ])
    step = run_task(
        "interview", input=text, schema=InterviewStep, user=interview.goal.user, validate=_validate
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


def start(goal: LearningGoal) -> Interview:
    """Raises AIError; the interview is saved only once the first question exists."""
    return _advance(Interview(goal=goal))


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
    for q, a in zip(interview.turns[::2], interview.turns[1::2], strict=False):
        if not a.get("skipped"):
            answered.append(f"- {q['text']} — {a['text']}")
    if answered:
        lines += ["**Answers so far**", *answered]
    return "\n".join(lines)


@transaction.atomic
def save_briefing(interview: Interview, briefing: str, granularity: str) -> None:
    goal = interview.goal
    goal.briefing = briefing.strip()
    if granularity in LearningGoal.Granularity.values:
        goal.granularity = granularity
    goal.save(update_fields=["briefing", "granularity", "updated_at"])  # this goal only
    interview.status = Interview.Status.SAVED
    interview.briefing = briefing.strip()
    interview.save(update_fields=["status", "briefing", "updated_at"])
