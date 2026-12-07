from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.utils.http import url_has_allowed_host_and_scheme
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from ai.engine import ai_available
from ai.errors import AIError
from catalog.models import Skill
from ai.errors import ValidationFailed
from planning import gaps, paths
from planning.forms import AddRequiredSkillForm, RequiredStatusForm, WeeklyHoursForm
from planning.models import PathProposal, RequiredSkill, Step, StepNote
from planning.schemas import PathProposalSchema
from profiles.services import get_or_create_profile, resolve_skill


@login_required
def dashboard(request):
    profile = get_or_create_profile(request.user)
    analysis = gaps.current_analysis(profile)
    path = paths.active_path(profile)
    open_proposal = profile.proposals.filter(applied_at__isnull=True, discarded_at__isnull=True).first()
    context = {"profile": profile, "analysis": analysis, "path": path, "open_proposal": open_proposal}
    if analysis:
        context["focus_gaps"] = analysis.required.select_related("skill").exclude(
            status=RequiredSkill.Status.KNOWN
        ).filter(importance=RequiredSkill.Importance.CORE)[:6]
    if path:
        steps = list(path.steps.all())
        context |= {
            "estimate": paths.estimate(steps, profile.weekly_hours),
            "next_step": paths.next_step(path),
            "difficulties": StepNote.objects.filter(
                step__path=path, kind=StepNote.Kind.DIFFICULTY
            ).select_related("step")[:5],
        }
    context["action"] = _next_action(profile, analysis, path, open_proposal, context.get("next_step"))
    return render(request, "planning/dashboard.html", context)


def _next_action(profile, analysis, path, proposal, step) -> dict:
    """The single most useful thing to do now."""
    if not profile.has_goal or not profile.skills.exists():
        return {"label": "Describe your skills and goal", "url": reverse("profile"),
                "why": "Everything else is personalized from your profile."}
    if not analysis:
        return {"label": "Run your gap analysis", "url": reverse("gap_analysis"),
                "why": "Find out what your goal needs that you do not have yet."}
    if proposal:
        return {"label": "Review the plan proposal", "url": reverse("path_proposal", args=[proposal.pk]),
                "why": "A new plan is waiting. Nothing changes until you apply it."}
    if not path:
        return {"label": "Build your learning path", "url": reverse("learning_path"),
                "why": "Turn the gaps into an ordered plan with estimates."}
    if step:
        return {"label": step.title, "url": reverse("learning_path") + f"#step-{step.key}",
                "why": step.objective, "step": step}
    return {"label": "Review your learning state", "url": reverse("learning_path"),
            "why": "All steps are done. Completion is not mastery: keep practising."}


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


# --- learning path --------------------------------------------------------------


@login_required
def learning_path(request):
    profile = get_or_create_profile(request.user)
    path = paths.active_path(profile)
    context = {
        "profile": profile,
        "path": path,
        "analysis": gaps.current_analysis(profile),
        "open_proposal": profile.proposals.filter(applied_at__isnull=True, discarded_at__isnull=True).first(),
        "ai_ready": ai_available(),
        "offer_fallback": request.session.pop("offer_path_fallback", False),
    }
    if path:
        steps = list(path.steps.prefetch_related("skills", "prerequisites", "notes"))
        context |= {
            "modules": [
                {"module": m, "steps": [s for s in steps if s.module_id == m.pk]}
                for m in path.modules.all()
            ],
            "estimate": paths.estimate(steps, profile.weekly_hours),
            "next_step": paths.next_step(path),
            "versions": profile.paths.count(),
            "stale_analysis": path.analysis_id != getattr(context["analysis"], "pk", None),
        }
    return render(request, "planning/learning_path.html", context)


@login_required
@require_POST
def path_propose(request):
    profile = get_or_create_profile(request.user)
    if not gaps.current_analysis(profile):
        messages.error(request, "Run the gap analysis first.")
        return redirect("gap_analysis")
    reason = request.POST.get("reason", "").strip()[:1000]
    try:
        if request.POST.get("mode") == "graph":
            proposal = paths.propose_with_graph(profile, reason)
        else:
            proposal = paths.propose_with_ai(profile, reason)
    except AIError as exc:
        messages.error(request, f"The planner failed: {exc.user_message} Your current plan was kept.")
        request.session["offer_path_fallback"] = True
        return redirect("learning_path")
    except ValidationFailed as exc:
        messages.error(request, f"Could not build a plan: {exc}")
        return redirect("learning_path")
    return redirect("path_proposal", pk=proposal.pk)


@login_required
def path_proposal(request, pk):
    proposal = get_object_or_404(PathProposal, pk=pk, profile__user=request.user)
    schema = PathProposalSchema.model_validate(proposal.payload)
    changes = {s["key"]: s for s in proposal.diff["steps"]}
    profile = proposal.profile
    total = sum(s.effort_hours for m in schema.modules for s in m.steps)
    return render(
        request,
        "planning/proposal.html",
        {
            "proposal": proposal,
            "schema": schema,
            "modules": [(m, [(s, changes.get(s.key, {})) for s in m.steps]) for m in schema.modules],
            "total_hours": total,
            "weeks": paths.estimate_hours(total, profile.weekly_hours),
        },
    )


@login_required
@require_POST
def path_proposal_decide(request, pk):
    proposal = get_object_or_404(PathProposal, pk=pk, profile__user=request.user)
    if request.POST.get("decision") == "apply":
        try:
            path = paths.apply_proposal(proposal)
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"Plan v{path.version} is now active.")
    else:
        paths.discard_proposal(proposal)
        messages.success(request, "Proposal discarded. Your plan did not change.")
    return redirect("learning_path")


def _back(request):
    """Redirect to a same-site ``next`` URL, or the learning path."""
    target = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return redirect(target)
    return redirect("learning_path")


def _own_step(request, pk) -> Step:
    return get_object_or_404(Step, pk=pk, path__profile__user=request.user)


@login_required
@require_POST
def step_status(request, pk):
    step = _own_step(request, pk)
    if not step.path.is_active:
        messages.error(request, "This step belongs to an older plan version.")
    elif (status := request.POST.get("status")) in Step.Status.values:
        paths.set_status(step, status)
    return _back(request)


@login_required
@require_POST
def step_note(request, pk):
    step = _own_step(request, pk)
    text = request.POST.get("text", "").strip()
    if text:
        StepNote.objects.create(step=step, text=text[:2000], kind=request.POST.get("kind", "difficulty"))
        messages.success(request, "Noted. It will be considered when your plan is updated.")
    return _back(request)


@login_required
@require_POST
def weekly_hours(request):
    profile = get_or_create_profile(request.user)
    form = WeeklyHoursForm(request.POST, instance=profile)
    if form.is_valid():
        form.save()
        messages.success(request, f"Availability set to {profile.weekly_hours} h/week. Estimates updated; the plan itself did not change.")
    else:
        messages.error(request, "Enter between 1 and 60 hours per week.")
    return redirect("learning_path")
