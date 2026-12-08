"""Specialist lesson reviews: localized proposals, deterministic checks, learner-controlled edits.

Every specialist shares one contract (``ReviewDraft``), one runner (``run_task``)
and one persistence model (``LessonReview`` / ``ReviewFinding``). A review is tied to
the exact lesson version it read. Findings never change the lesson by themselves:
the learner applies a non-conflicting selection, which creates a new lesson version
(``based_on`` the reviewed one); the previous version stays and can be restored.
Exercises, attempts, evidence and progress are never touched.
"""

import re
from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from ai.engine import run_task
from ai.errors import AIError
from ai.models import AIRun
from learning.models import Lesson, LessonReview, ReviewFinding
from learning.rendering import FENCE, safe_mermaid
from learning.schemas import ReviewDraft
from learning.services import current_lesson, earlier_state

Op = ReviewFinding.Operation


@dataclass(frozen=True)
class Specialist:
    key: str
    label: str
    action: str
    default: bool  # part of the default full review


SPECIALISTS = {
    s.key: s
    for s in [
        Specialist("technical", "Technical Reviewer", "Technical review", True),
        Specialist("pedagogical", "Pedagogical Reviewer", "Pedagogical review", True),
        Specialist("visual", "Visual Learning Designer", "Enhance visually", True),
        Specialist("examples", "Example Designer", "Improve examples", True),
        Specialist("accessibility", "Accessibility Reviewer", "Accessibility review", False),
        Specialist("freshness", "Content Freshness Reviewer", "Content freshness review", False),
    ]
}
MAX_CONTENT_CHARS = 12000
HTML_TAG = re.compile(r"<\s*/?\s*[a-zA-Z!]")
INLINE_CODE = re.compile(r"`[^`\n]*`")
HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")


# --- context -------------------------------------------------------------------


def review_input(lesson: Lesson, specialist: str) -> str:
    """Only what this specialist needs: the step, a short learner line, one copy of the lesson."""
    step = lesson.step
    goal = step.path.goal
    profile = goal.profile
    declared = ", ".join(f"{d.skill.name} ({d.get_level_display().lower()})" for d in profile.skills.select_related("skill"))
    lines = [
        "## Step",
        f"{step.title} — {step.objective}",
        f"Central question: {lesson.central_question}",
        "",
        "## Learner",
        f"{profile.current_role or 'Developer'}, {profile.years_experience} years. Declared (self-reported): {declared or 'none'}",
        f"Goal: {goal.goal}",
    ]
    if specialist == "pedagogical":
        steps = list(step.path.steps.all())
        earlier = [s for s in steps if s.order < step.order]
        later = [s for s in steps if s.order > step.order]
        lines += ["", "## Earlier steps with what the learner has really done"]
        lines += [f"- {s.title} [{earlier_state(s)}]" for s in earlier] or ["- (this is the first step)"]
        lines += ["", "## Later steps (taught after this one)"]
        lines += [f"- {s.title}" for s in later[:8]] or ["- (none)"]
    if specialist in ("examples", "pedagogical"):
        exercises = list(step.exercises.all()[:6])
        if exercises:
            lines += ["", "## Active exercises of this step (never solve them)"]
            lines += [f"- {e.title}: {e.prompt_markdown[:400]}" for e in exercises]
    if specialist == "freshness":
        lines += ["", f"Today's date: {timezone.localdate().isoformat()}. You have no web access in this review."]
    lines += ["", f"## Lesson under review (version {lesson.version})", "<<<LESSON", lesson.content_markdown, "LESSON>>>"]
    return "\n".join(lines)


# --- anchors, safety and conflicts -----------------------------------------------


def headings(text: str) -> list[tuple[int, int, str]]:
    """(offset, level, title) of Markdown headings outside fenced code blocks."""
    found, offset, in_fence = [], 0, False
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        elif not in_fence and (m := HEADING.match(line.rstrip("\n"))):
            found.append((offset, len(m.group(1)), m.group(2).strip()))
        offset += len(line)
    return found


def _heading_title(anchor: str) -> str:
    return anchor.strip().lstrip("#").strip()


def locate(text: str, finding) -> tuple[int, int]:
    """Span the finding edits in ``text``; inserts have start == end. Raises ValueError with the reason."""
    op = finding.operation
    if op in (Op.INSERT_BEFORE, Op.INSERT_AFTER):
        title = _heading_title(finding.anchor)
        hs = headings(text)
        matches = [i for i, h in enumerate(hs) if h[2] == title]
        if not matches:
            raise ValueError(f"no section titled “{title[:80]}”")
        if len(matches) > 1:
            raise ValueError(f"several sections are titled “{title[:80]}”")
        i = matches[0]
        if op == Op.INSERT_BEFORE:
            return hs[i][0], hs[i][0]
        level = hs[i][1]
        end = next((h[0] for h in hs[i + 1:] if h[1] <= level), len(text))
        return end, end
    if op in (Op.REPLACE, Op.REMOVE):
        if not finding.anchor.strip():
            raise ValueError("the anchor is empty")
        count = text.count(finding.anchor)
        if count == 0:
            raise ValueError("the anchor passage is not in this lesson version")
        if count > 1:
            raise ValueError(f"the anchor passage occurs {count} times")
        start = text.index(finding.anchor)
        return start, start + len(finding.anchor)
    raise ValueError("a recommendation does not edit the lesson")


def _prose(markdown: str) -> str:
    return INLINE_CODE.sub("", re.sub(r"```.*?```", "", markdown, flags=re.S))


def _fences(markdown: str) -> int:
    return sum(1 for line in markdown.splitlines() if line.lstrip().startswith("```"))


def change_problems(text: str, finding) -> list[str]:
    """Why applying ``finding`` alone to ``text`` would produce unsafe or broken Markdown.

    Checks the resulting document, not the proposed snippet in isolation, so a replacement
    inside a diagram or code block is judged in its real context."""
    problems = []
    if len(finding.content_markdown) > MAX_CONTENT_CHARS:
        problems.append("the proposed content is too long for a localized change")
    result = compose(text, [finding])
    if _fences(result) % 2:
        problems.append("the change leaves a code block unclosed")
    before = set(FENCE.findall(text))
    if any(not safe_mermaid(src) for src in FENCE.findall(result) if src not in before):
        problems.append("a Mermaid diagram uses a forbidden type, directive, link or style")
    if len(HTML_TAG.findall(_prose(result))) > len(HTML_TAG.findall(_prose(text))):
        problems.append("raw HTML is not allowed")
    if len(re.findall(r"javascript:|data:text/html", _prose(result), re.I)) > len(re.findall(r"javascript:|data:text/html", _prose(text), re.I)):
        problems.append("script links are not allowed")
    return problems


def _normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def check(finding: ReviewFinding, text: str, specialist: str) -> None:
    """Set evidence_found, and mark the finding invalid (with the reason) if it cannot be applied."""
    finding.evidence_found = not finding.evidence.strip() or _normalized(finding.evidence) in _normalized(text)
    reasons = []
    if specialist == "freshness" and finding.operation in (Op.REPLACE, Op.REMOVE):
        reasons.append("a freshness review without a verified source may only add a note or recommend")
    if finding.changes_lesson:
        try:
            locate(text, finding)
        except ValueError as exc:
            reasons.append(str(exc))
        else:
            if finding.operation in (Op.INSERT_BEFORE, Op.INSERT_AFTER, Op.REPLACE) and not finding.content_markdown.strip():
                reasons.append("no content was proposed")
            reasons += change_problems(text, finding)
    if reasons:
        finding.status = ReviewFinding.Status.INVALID
        finding.invalid_reason = "; ".join(reasons)[:300]


def conflicts(findings: list[ReviewFinding], text: str) -> dict[int, list[ReviewFinding]]:
    """Pairs of findings that edit overlapping parts of ``text`` (an insert inside or at the edge of a replaced span)."""
    spans = []
    for f in findings:
        if f.changes_lesson and f.status == ReviewFinding.Status.OPEN:
            try:
                spans.append((f, *locate(text, f)))
            except ValueError:
                continue
    result: dict[int, list[ReviewFinding]] = {}
    for i, (a, a0, a1) in enumerate(spans):
        for b, b0, b1 in spans[i + 1:]:
            a_point, b_point = a0 == a1, b0 == b1
            if a_point and b_point:
                clash = False  # two inserts at one point are both kept, in a fixed order
            elif a_point:
                clash = b0 <= a0 <= b1
            elif b_point:
                clash = a0 <= b0 <= a1
            else:
                clash = a0 < b1 and b0 < a1
            if clash:
                result.setdefault(a.pk, []).append(b)
                result.setdefault(b.pk, []).append(a)
    return result


def compose(text: str, findings: list[ReviewFinding]) -> str:
    """Apply non-conflicting findings to ``text`` deterministically (all located on the same text)."""
    order = list(SPECIALISTS)
    edits = []
    for f in findings:
        start, end = locate(text, f)
        new = "" if f.operation == Op.REMOVE else f.content_markdown.strip()
        if start == end:
            new = f"{new}\n\n"
            if start > 0 and not text[:start].endswith("\n\n"):
                new = ("\n" if text[:start].endswith("\n") else "\n\n") + new
        specialist = getattr(getattr(f, "review", None), "specialist", "")
        rank = (order.index(specialist) if specialist in order else 99, f.pk or 0)
        edits.append((start, end, rank, new))
    # Inserts at the same point keep specialist order: apply from the end, later ranks first.
    for start, end, _, new in sorted(edits, key=lambda e: (e[0], e[1], e[2]), reverse=True):
        text = text[:start] + new + text[end:]
    return text


# --- running a review ------------------------------------------------------------


def latest_review(lesson: Lesson, specialist: str) -> LessonReview | None:
    return lesson.reviews.filter(specialist=specialist, status=LessonReview.Status.SUCCEEDED).first()


def run_review(lesson: Lesson, specialist: str, user=None) -> LessonReview:
    """One specialist, one call. A failure is recorded and raised; other reviews are unaffected."""
    started = timezone.now()
    task = f"review_{specialist}"
    try:
        draft = run_task(task, input=review_input(lesson, specialist), schema=ReviewDraft, user=user, timeout=300)
    finally:
        run = AIRun.objects.filter(task=task, created_at__gte=started).order_by("-created_at").first()
    meta = {
        "prompt_version": run.prompt_version if run else "",
        "model": run.model if run else "",
        "input_tokens": run.input_tokens if run else None,
        "output_tokens": run.output_tokens if run else None,
        "duration_ms": run.duration_ms if run else None,
    }
    with transaction.atomic():
        review = LessonReview.objects.create(
            lesson=lesson, specialist=specialist, status=LessonReview.Status.SUCCEEDED, summary=draft.summary, **meta
        )
        # Refs stay unique per lesson version across repeated reviews (e.g. EXA-3 after EXA-1, EXA-2).
        offset = ReviewFinding.objects.filter(review__lesson=lesson, review__specialist=specialist).count()
        for i, item in enumerate(draft.findings[:25], start=offset + 1):
            finding = ReviewFinding(review=review, ref=f"{specialist[:3].upper()}-{i}", **item.model_dump())
            check(finding, lesson.content_markdown, specialist)
            finding.save()
    return review


def record_failure(lesson: Lesson, specialist: str, exc: AIError) -> LessonReview:
    return LessonReview.objects.create(
        lesson=lesson, specialist=specialist, status=LessonReview.Status.FAILED, failure=exc.user_message[:300]
    )


# --- applying and undoing ----------------------------------------------------------


class CannotApply(Exception):
    pass


def lineage_of(lesson: Lesson) -> list[Lesson]:
    """``lesson`` and the versions it was composed from by applying reviews."""
    chain = [lesson]
    while chain[-1].based_on_id and len(chain) < 50:
        chain.append(chain[-1].based_on)
    return chain


def is_current_for(finding: ReviewFinding, lesson: Lesson) -> bool:
    """A finding can still be applied if ``lesson`` is the version it reviewed, or was composed from it
    by review edits only. A lesson regenerated by the author makes the finding stale."""
    return finding.review.lesson_id in {v.pk for v in lineage_of(lesson)}


@transaction.atomic
def apply(step, finding_ids: list[int], confirm_remove: bool = False) -> Lesson:
    lesson = current_lesson(step)
    if lesson is None:
        raise CannotApply("There is no lesson to change.")
    lesson = Lesson.objects.select_for_update().get(pk=lesson.pk)
    findings = list(
        ReviewFinding.objects.select_related("review").filter(pk__in=finding_ids, review__lesson__step__in=step.lineage())
    )
    if not findings:
        raise CannotApply("Select at least one proposal.")
    text = lesson.content_markdown
    for f in findings:
        if f.status != ReviewFinding.Status.OPEN:
            raise CannotApply(f"{f.ref} is {f.get_status_display().lower()}.")
        if not f.changes_lesson:
            raise CannotApply(f"{f.ref} is a recommendation; it has no change to apply.")
        if not is_current_for(f, lesson):
            raise CannotApply(f"{f.ref} was written for another version of the lesson; run the review again.")
        if f.operation == Op.REMOVE and not confirm_remove:
            raise CannotApply(f"{f.ref} removes text; confirm the removal explicitly.")
        try:
            locate(text, f)
        except ValueError as exc:
            raise CannotApply(f"{f.ref} no longer fits the lesson: {exc}.") from exc
    clashes = conflicts(findings, text)
    if clashes:
        first = next(iter(clashes))
        a = next(f for f in findings if f.pk == first)
        raise CannotApply(f"{a.ref} and {clashes[first][0].ref} change the same passage; choose one.")
    new_text = compose(text, findings)
    if _fences(new_text) % 2:
        raise CannotApply("Together these changes would leave a code block unclosed.")
    previous = Lesson.objects.filter(step__in=step.lineage())
    version = (previous.order_by("-version").values_list("version", flat=True).first() or 0) + 1
    previous.filter(is_current=True).update(is_current=False)
    new = Lesson.objects.create(
        step=lesson.step,
        version=version,
        is_current=True,
        central_question=lesson.central_question,
        content_markdown=new_text,
        focus=("Review edits: " + ", ".join(f.ref for f in findings))[:500],
        prompt_version="review",
        model="",
        based_on=lesson,
    )
    ReviewFinding.objects.filter(pk__in=[f.pk for f in findings]).update(status=ReviewFinding.Status.APPLIED, applied_to=new)
    return new


@transaction.atomic
def undo(step) -> Lesson:
    """Make the version the current lesson was composed from current again; its applied findings reopen.
    The composed version stays in the history."""
    lesson = current_lesson(step)
    if not lesson or not lesson.based_on_id:
        raise CannotApply("The current lesson was not produced by review edits.")
    Lesson.objects.filter(step__in=step.lineage(), is_current=True).update(is_current=False)
    Lesson.objects.filter(pk=lesson.based_on_id).update(is_current=True)
    ReviewFinding.objects.filter(applied_to=lesson).update(status=ReviewFinding.Status.OPEN, applied_to=None)
    return Lesson.objects.get(pk=lesson.based_on_id)


def reject(step, finding_ids: list[int]) -> int:
    return ReviewFinding.objects.filter(
        pk__in=finding_ids, review__lesson__step__in=step.lineage(), status=ReviewFinding.Status.OPEN
    ).update(status=ReviewFinding.Status.REJECTED)
