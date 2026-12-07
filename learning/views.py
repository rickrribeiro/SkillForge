from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from ai.engine import ai_available
from ai.errors import AIError
from learning import services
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
