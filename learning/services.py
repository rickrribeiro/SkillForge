"""Study workspace services: context slices for the agents, lessons on demand."""

import re

from django.db import transaction

from ai.engine import get_engine, load_prompt, run_task
from ai.errors import ValidationFailed
from learning.models import Lesson
from learning.schemas import LessonDraft
from planning.models import RequiredSkill, Step

MIN_LESSON_CHARS = 6000
MIN_SECTIONS = 5


def current_lesson(step: Step) -> Lesson | None:
    return Lesson.objects.filter(step__in=step.lineage(), is_current=True).order_by("-created_at").first()


def learner_block(step: Step) -> str:
    goal = step.path.goal
    profile = goal.profile
    declared = ", ".join(
        f"{d.skill.name} ({d.get_level_display().lower()})" for d in profile.skills.select_related("skill")
    )
    lines = [
        "## Learner",
        f"{profile.current_role or 'Developer'}, {profile.years_experience} years. Declared (self-reported): {declared or 'none'}",
        f"Goal: {goal.goal}",
        f"Preferences: {goal.all_preferences or 'none'}",
    ]
    return "\n".join(lines)


def step_block(step: Step) -> str:
    """The step plus only the context a lesson needs: skills, bridges, neighbours, difficulties."""
    analysis = step.path.analysis
    skills = list(step.skills.all())
    required = {
        r.skill_id: r
        for r in RequiredSkill.objects.filter(analysis=analysis, skill__in=skills).prefetch_related("transfers_from")
    }
    lines = [
        "## This step",
        f"Title: {step.title}",
        f"Kind: {step.get_kind_display()}",
        f"Objective: {step.objective}",
        f"Why it is in the plan: {step.rationale}",
        f"Expected outcome: {step.outcome}",
        "Completion criteria: " + "; ".join(step.completion_criteria),
        "",
        "## Skills taught here",
    ]
    for skill in skills:
        r = required.get(skill.pk)
        line = f"- {skill.name}"
        if r and r.transfer_note:
            line += f" (bridge from {', '.join(s.name for s in r.transfers_from.all())}: {r.transfer_note})"
        lines.append(line)
    steps = list(step.path.steps.all())
    earlier = [s for s in steps if s.order < step.order]
    later = [s for s in steps if s.order > step.order]
    lines += ["", "## Already taught in earlier steps (build on these, do not re-teach)"]
    lines += [f"- {s.title}: {s.objective}" for s in earlier] or ["- (this is the first step)"]
    lines += ["", "## Taught later (mention at most, do not explain in depth)"]
    lines += [f"- {s.title}" for s in later[:8]] or ["- (nothing)"]
    difficulties = [n.text for s in step.lineage() for n in s.notes.all() if n.kind == "difficulty"]
    if difficulties:
        lines += ["", "## Difficulties the learner reported on this step"]
        lines += [f"- {d}" for d in difficulties[:5]]
    return "\n".join(lines)


def validate_lesson(draft: LessonDraft) -> None:
    problems = []
    body = draft.content_markdown
    if len(body) < MIN_LESSON_CHARS:
        problems.append(
            f"The lesson is too short ({len(body)} characters). Explain the mechanism, examples, "
            "failure modes and trade-offs in depth."
        )
    if len(re.findall(r"^## ", body, re.M)) < MIN_SECTIONS:
        problems.append(f"Use at least {MIN_SECTIONS} '##' sections following the required shape.")
    if "[!ANSWER]" not in body:
        problems.append("Add 'Check your understanding' questions with > [!ANSWER] callouts.")
    if "```" not in body:
        problems.append("Include concrete code examples in fenced code blocks.")
    if not draft.central_question.strip():
        problems.append("central_question is empty.")
    if problems:
        raise ValidationFailed(problems)


def generate_lesson(step: Step, focus: str = "") -> Lesson:
    """On-demand masterclass. Raises AIError; the current lesson stays if generation fails."""
    text = "\n\n".join([learner_block(step), step_block(step)])
    if focus:
        text += f"\n\n## The learner asked for a different explanation\n{focus}\nKeep the same subject; change the angle, analogies and examples."
    draft = run_task(
        "lesson",
        input=text,
        schema=LessonDraft,
        user=step.path.goal.user,
        validate=validate_lesson,
        timeout=300,
    )
    with transaction.atomic():
        previous = Lesson.objects.filter(step__in=step.lineage())
        version = (previous.order_by("-version").values_list("version", flat=True).first() or 0) + 1
        previous.update(is_current=False)
        return Lesson.objects.create(
            step=step,
            version=version,
            central_question=draft.central_question.strip()[:300],
            content_markdown=draft.content_markdown,
            focus=focus[:500],
            prompt_version=load_prompt("lesson")[0],
            model=get_engine().model_name(),
        )
