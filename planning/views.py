from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from ai.engine import ai_available
from ai.errors import AIError
from catalog.models import Skill
from planning import gaps
from planning.forms import AddRequiredSkillForm, RequiredStatusForm
from planning.models import RequiredSkill
from profiles.services import get_or_create_profile, resolve_skill


@login_required
def dashboard(request):
    profile = get_or_create_profile(request.user)
    return render(request, "planning/dashboard.html", {"profile": profile})


# --- gap analysis -------------------------------------------------------------


@login_required
def gap_analysis(request):
    profile = get_or_create_profile(request.user)
    analysis = gaps.current_analysis(profile)
    groups = []
    if analysis:
        required = analysis.required.select_related("skill").prefetch_related("transfers_from")
        prereqs = {}
        for p in analysis.prerequisites.select_related("requires"):
            prereqs.setdefault(p.skill_id, []).append(p.requires)
        for status, label in RequiredSkill.Status.choices:
            rows = [r for r in required if r.status == status]
            for r in rows:
                r.prereq_list = prereqs.get(r.skill_id, [])
            groups.append({"status": status, "label": label, "rows": rows})
    return render(
        request,
        "planning/gap_analysis.html",
        {
            "profile": profile,
            "analysis": analysis,
            "groups": groups,
            "add_form": AddRequiredSkillForm(),
            "ai_ready": ai_available(),
            "skill_names": Skill.objects.visible_to(request.user).values_list("name", flat=True),
            "offer_fallback": request.session.pop("offer_gap_fallback", False),
        },
    )


@login_required
@require_POST
def gap_run(request):
    profile = get_or_create_profile(request.user)
    if not profile.has_goal:
        messages.error(request, "Add a learning goal to your profile first.")
        return redirect("profile")
    if request.POST.get("mode") == "graph":
        try:
            gaps.analyze_with_graph(profile)
        except gaps.FallbackUnavailable as exc:
            messages.error(request, str(exc))
        else:
            messages.warning(request, "Fallback analysis created from the skill graph (no AI).")
        return redirect("gap_analysis")
    try:
        gaps.analyze_with_ai(profile)
    except AIError as exc:
        messages.error(
            request,
            f"AI gap analysis failed: {exc.user_message} Your previous analysis was kept.",
        )
        request.session["offer_gap_fallback"] = True
    else:
        messages.success(request, "Gap analysis ready. Review and correct it, then confirm.")
    return redirect("gap_analysis")


def _own_required(request, pk) -> RequiredSkill:
    return get_object_or_404(
        RequiredSkill, pk=pk, analysis__profile__user=request.user, analysis__is_current=True
    )


@login_required
@require_POST
def gap_skill_status(request, pk):
    required = _own_required(request, pk)
    form = RequiredStatusForm(request.POST, instance=required)
    if form.is_valid():
        required = form.save(commit=False)
        required.edited_by_learner = True
        required.save()
        messages.success(request, f"{required.skill.name} marked as {required.get_status_display().lower()}.")
    return redirect("gap_analysis")


@login_required
@require_POST
def gap_skill_remove(request, pk):
    required = _own_required(request, pk)
    with transaction.atomic():
        required.analysis.prerequisites.filter(skill=required.skill).delete()
        required.analysis.prerequisites.filter(requires=required.skill).delete()
        required.delete()
    messages.success(request, f"Removed {required.skill.name} from the required skills.")
    return redirect("gap_analysis")


@login_required
@require_POST
def gap_skill_add(request):
    profile = get_or_create_profile(request.user)
    analysis = gaps.current_analysis(profile)
    form = AddRequiredSkillForm(request.POST)
    if analysis and form.is_valid():
        skill = resolve_skill(request.user, form.cleaned_data["name"])
        try:
            RequiredSkill.objects.create(
                analysis=analysis,
                skill=skill,
                status=form.cleaned_data["status"],
                rationale="Added by you.",
                edited_by_learner=True,
                order=analysis.required.count(),
            )
        except IntegrityError:
            messages.warning(request, f"{skill.name} is already in the list.")
        else:
            messages.success(request, f"Added {skill.name}.")
    return redirect("gap_analysis")


@login_required
@require_POST
def gap_confirm(request):
    analysis = gaps.current_analysis(get_or_create_profile(request.user))
    if analysis:
        gaps.confirm(analysis)
        messages.success(request, "Gap analysis confirmed. You can now build your learning path.")
        return redirect("learning_path")
    return redirect("gap_analysis")


@login_required
def learning_path(request):
    return render(request, "planning/learning_path.html", {})
