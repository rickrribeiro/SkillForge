from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from ai.engine import ai_available
from ai.errors import AIError, ValidationFailed
from learning import practice, services
from learning.models import Adaptation, Exercise
from learning.rendering import render_markdown
from planning import paths
from planning.models import Step


def own_step(request, pk) -> Step:
    return get_object_or_404(
        Step.objects.select_related("path", "path__profile", "module"), pk=pk, path__profile__user=request.user
    )


@login_required
def study(request, pk):
    step = own_step(request, pk)
    lesson = services.current_lesson(step)
    path = step.path
    steps = list(path.steps.all())
    position = steps.index(step)
    return render(
        request,
        "learning/study.html",
        {
            "step": step,
            "path": path,
            "lesson": lesson,
            "lesson_html": render_markdown(lesson.content_markdown) if lesson else "",
            "previous_step": steps[position - 1] if position > 0 else None,
            "following_step": steps[position + 1] if position + 1 < len(steps) else None,
            "next_step": paths.next_step(path) if path.is_active else None,
            "ai_ready": ai_available(),
            "notes": [n for s in step.lineage() for n in s.notes.all()],
        },
    )


@login_required
@require_POST
def lesson_generate(request, pk):
    step = own_step(request, pk)
    focus = request.POST.get("focus", "").strip()[:500]
    try:
        services.generate_lesson(step, focus=focus)
    except AIError as exc:
        messages.error(request, f"The lesson could not be generated: {exc.user_message}"
                       + (" The previous version is still here." if services.current_lesson(step) else ""))
    else:
        if step.status == Step.Status.TODO and step.path.is_active:
            paths.set_status(step, Step.Status.IN_PROGRESS)
        messages.success(request, "Your masterclass is ready." if not focus else "New explanation ready. The previous version is kept.")
    return redirect("study", pk=step.pk)


# --- practice and assessment (E4, E5) -------------------------------------------


def _practice_context(request, step):
    exercises = list(practice.exercises_for(step).prefetch_related("attempts"))
    for ex in exercises:
        ex.prompt_html = render_markdown(ex.prompt_markdown)
        ex.latest = ex.attempts.first()
        if ex.latest:
            ex.latest.feedback_html = render_markdown(ex.latest.feedback)
        ex.solution_html = render_markdown(ex.reference_answer) if ex.solution_revealed_at else ""
        ex.draft = request.session.pop(f"draft-{ex.pk}", "")
    adaptation = Adaptation.objects.filter(
        step__in=step.lineage(), status=Adaptation.Status.PROPOSED
    ).select_related("attempt", "attempt__exercise").first()
    return {
        "step": step,
        "path": step.path,
        "exercises": exercises,
        "adaptation": adaptation,
        "ai_ready": ai_available(),
    }


@login_required
def practice_page(request, pk):
    step = own_step(request, pk)
    return render(request, "learning/practice.html", _practice_context(request, step))


@login_required
@require_POST
def practice_generate(request, pk):
    step = own_step(request, pk)
    try:
        practice.generate_exercises(step)
    except AIError as exc:
        messages.error(request, f"Exercises could not be generated: {exc.user_message}")
    return redirect("practice", pk=step.pk)


def _own_exercise(request, pk) -> Exercise:
    return get_object_or_404(Exercise.objects.select_related("step__path"), pk=pk, step__path__profile__user=request.user)


@login_required
@require_POST
def exercise_answer(request, pk):
    exercise = _own_exercise(request, pk)
    answer = request.POST.get("answer", "").strip()[:8000]
    if not answer:
        messages.error(request, "Write an answer first.")
    else:
        try:
            attempt = practice.assess(exercise, answer)
        except AIError as exc:
            messages.error(request, f"Your answer could not be assessed: {exc.user_message} Nothing was recorded; your text is below.")
            request.session[f"draft-{exercise.pk}"] = answer
        else:
            messages.success(request, f"Assessed: {attempt.get_verdict_display()}.")
    return redirect(reverse("practice", args=[exercise.step_id]) + f"#exercise-{exercise.pk}")


@login_required
@require_POST
def exercise_reveal(request, pk):
    exercise = _own_exercise(request, pk)
    practice.reveal(exercise, request.POST.get("what", "hint"))
    return redirect(reverse("practice", args=[exercise.step_id]) + f"#exercise-{exercise.pk}")


@login_required
@require_POST
def adaptation_decide(request, pk):
    adaptation = get_object_or_404(Adaptation, pk=pk, step__path__profile__user=request.user)
    step = adaptation.step
    try:
        outcome = practice.decide(adaptation, accept=request.POST.get("decision") == "accept")
    except ValidationFailed as exc:
        messages.error(request, f"The plan change could not be built: {exc}")
        return redirect("practice", pk=step.pk)
    if outcome is None:
        messages.success(request, "Suggestion dismissed.")
        return redirect("practice", pk=step.pk)
    kind, value = outcome
    try:
        if kind == "lesson":
            services.generate_lesson(step, focus=value)
            messages.success(request, "A new explanation targeting your difficulty is ready.")
            return redirect("study", pk=step.pk)
        if kind == "exercise":
            practice.generate_exercises(step, focus=value, count=1)
            messages.success(request, "A new exercise targeting your difficulty was added.")
            return redirect("practice", pk=step.pk)
    except AIError as exc:
        messages.error(request, f"The suggestion was accepted but generation failed: {exc.user_message} Try again from the page.")
        return redirect("practice", pk=step.pk)
    if kind == "proposal":
        return redirect("path_proposal", pk=value.pk)
    return redirect("study", pk=value.pk)
