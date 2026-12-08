from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from ai.engine import ai_available
from ai.errors import AIError, ValidationFailed
from ai.locks import AlreadyRunning, running, single_flight, tell_busy
from catalog.models import Skill
from planning import gaps, overview, paths
from planning.forms import AddRequiredSkillForm, RequiredStatusForm, WeeklyHoursForm
from planning.models import PathProposal, RequiredSkill, Step, StepNote
from planning.schemas import PathProposalSchema
from profiles.goals import active_goal, goal_view
from profiles.models import LearningGoal
from profiles.services import get_or_create_profile, resolve_skill


@login_required
def dashboard(request):
    """Global workspace: the active goal first, then the others."""
    profile = get_or_create_profile(request.user)
    current = active_goal(request.user)
    goals = profile.goals.exclude(status=LearningGoal.Status.ARCHIVED)
    context = {"profile": profile, "has_skills": profile.skills.exists()}
    if current:
        summary = overview.summarize(current)
        context |= {
            "goal": current,
            "summary": summary,
            "focus_gaps": summary.analysis.required.select_related("skill").exclude(
                status=RequiredSkill.Status.KNOWN
            ).filter(importance=RequiredSkill.Importance.CORE)[:6] if summary.analysis else [],
            "estimate": paths.estimate(list(summary.path.steps.all()), current.weekly_hours) if summary.path else None,
            "difficulties": StepNote.objects.filter(
                step__path=summary.path, kind=StepNote.Kind.DIFFICULTY
            ).select_related("step")[:5] if summary.path else [],
            "others": [overview.summarize(g) for g in goals.exclude(pk=current.pk)[:4]],
            "suggestions": overview.pending_suggestions(summary.path)[:3],
        }
    return render(request, "planning/dashboard.html", context)


# --- gap analysis -------------------------------------------------------------


@goal_view
def gap_analysis(request, goal):
    analysis = gaps.current_analysis(goal)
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
            "goal": goal,
            "analysis": analysis,
            "profile_changed": bool(analysis) and goal.profile.updated_at > analysis.created_at,
            "groups": groups,
            "add_form": AddRequiredSkillForm(),
            "ai_ready": ai_available(),
            "skill_names": Skill.objects.visible_to(request.user).values_list("name", flat=True),
            "offer_fallback": request.session.pop("offer_gap_fallback", False),
            "in_flight": running(f"gap:{goal.pk}"),
        },
    )


@require_POST
@goal_view
def gap_run(request, goal):
    if not goal.has_goal:
        messages.error(request, "Describe this learning goal first.")
        return redirect("goal_overview", goal.pk)
    if request.POST.get("mode") == "graph":
        try:
            gaps.analyze_with_graph(goal)
        except gaps.FallbackUnavailable as exc:
            messages.error(request, str(exc))
        else:
            messages.warning(request, "Fallback analysis created from the skill graph (no AI).")
        return redirect("gap_analysis", goal.pk)
    try:
        with single_flight(f"gap:{goal.pk}", "The gap analysis"):
            gaps.analyze_with_ai(goal)
    except AlreadyRunning as exc:
        tell_busy(request, exc)
    except AIError as exc:
        messages.error(
            request,
            f"AI gap analysis failed: {exc.user_message} Your previous analysis was kept.",
        )
        request.session["offer_gap_fallback"] = True
    else:
        messages.success(request, "Gap analysis ready. Review and correct it, then confirm.")
    return redirect("gap_analysis", goal.pk)


def _own_required(request, pk) -> RequiredSkill:
    required = get_object_or_404(
        RequiredSkill.objects.select_related("analysis__goal__profile"), pk=pk, analysis__goal__profile__user=request.user, analysis__is_current=True
    )
    request.goal = required.analysis.goal
    return required


@login_required
@require_POST
def gap_skill_status(request, pk):
    required = _own_required(request, pk)
    goal = request.goal
    form = RequiredStatusForm(request.POST, instance=required)
    if form.is_valid():
        required = form.save(commit=False)
        required.edited_by_learner = True
        required.save()
        messages.success(request, f"{required.skill.name} marked as {required.get_status_display().lower()}.")
    return redirect("gap_analysis", goal.pk)


@login_required
@require_POST
def gap_skill_remove(request, pk):
    required = _own_required(request, pk)
    goal = request.goal
    with transaction.atomic():
        required.analysis.prerequisites.filter(skill=required.skill).delete()
        required.analysis.prerequisites.filter(requires=required.skill).delete()
        required.delete()
    messages.success(request, f"Removed {required.skill.name} from the required skills.")
    return redirect("gap_analysis", goal.pk)


@require_POST
@goal_view
def gap_skill_add(request, goal):
    analysis = gaps.current_analysis(goal)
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
    return redirect("gap_analysis", goal.pk)


@require_POST
@goal_view
def gap_confirm(request, goal):
    analysis = gaps.current_analysis(goal)
    if analysis:
        gaps.confirm(analysis)
        messages.success(request, "Gap analysis confirmed. You can now build your learning path.")
        return redirect("learning_path", goal.pk)
    return redirect("gap_analysis", goal.pk)


# --- learning path --------------------------------------------------------------


@goal_view
def learning_path(request, goal):
    path = paths.active_path(goal)
    context = {
        "goal": goal,
        "path": path,
        "analysis": gaps.current_analysis(goal),
        "open_proposal": goal.proposals.filter(applied_at__isnull=True, discarded_at__isnull=True).first(),
        "ai_ready": ai_available(),
        "offer_fallback": request.session.pop("offer_path_fallback", False),
        "in_flight": running(f"plan:{goal.pk}"),
    }
    if path:
        steps = list(path.steps.select_related("carried_from").prefetch_related("skills", "prerequisites", "notes"))
        overview.annotate_evidence(path, steps)
        context |= {
            "modules": [
                {"module": m, "steps": [s for s in steps if s.module_id == m.pk]}
                for m in path.modules.all()
            ],
            "estimate": paths.estimate(steps, goal.weekly_hours),
            "next_step": paths.next_step(path),
            "versions": goal.paths.count(),
            "stale_analysis": path.analysis_id != getattr(context["analysis"], "pk", None),
        }
    return render(request, "planning/learning_path.html", context)


@require_POST
@goal_view
def path_propose(request, goal):
    if not gaps.current_analysis(goal):
        messages.error(request, "Run the gap analysis first.")
        return redirect("gap_analysis", goal.pk)
    reason = request.POST.get("reason", "").strip()[:1000]
    try:
        if request.POST.get("mode") == "graph":
            proposal = paths.propose_with_graph(goal, reason)
        else:
            with single_flight(f"plan:{goal.pk}", "The planner"):
                proposal = paths.propose_with_ai(goal, reason)
    except AlreadyRunning as exc:
        tell_busy(request, exc)
        return redirect("learning_path", goal.pk)
    except AIError as exc:
        messages.error(request, f"The planner failed: {exc.user_message} Your current plan was kept.")
        request.session["offer_path_fallback"] = True
        return redirect("learning_path", goal.pk)
    except ValidationFailed as exc:
        messages.error(request, f"Could not build a plan: {exc}")
        return redirect("learning_path", goal.pk)
    return redirect("path_proposal", pk=proposal.pk)


def _own_proposal(request, pk) -> PathProposal:
    proposal = get_object_or_404(PathProposal.objects.select_related("goal__profile"), pk=pk, goal__profile__user=request.user)
    request.goal = proposal.goal
    return proposal


@login_required
def path_proposal(request, pk):
    proposal = _own_proposal(request, pk)
    schema = PathProposalSchema.model_validate(proposal.payload)
    changes = {s["key"]: s for s in proposal.diff["steps"]}
    goal = proposal.goal
    total = sum(s.effort_hours for m in schema.modules for s in m.steps)
    return render(
        request,
        "planning/proposal.html",
        {
            "goal": goal,
            "proposal": proposal,
            "schema": schema,
            "modules": [(m, [(s, changes.get(s.key, {})) for s in m.steps]) for m in schema.modules],
            "total_hours": total,
            "weeks": paths.estimate_hours(total, goal.weekly_hours),
        },
    )


@login_required
@require_POST
def path_proposal_decide(request, pk):
    proposal = _own_proposal(request, pk)
    goal = proposal.goal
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
    return redirect("learning_path", goal.pk)


def _back(request):
    """Redirect to a same-site ``next`` URL, or the learning path."""
    target = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return redirect(target)
    return redirect("learning_path", request.goal.pk)


def _own_step(request, pk) -> Step:
    step = get_object_or_404(Step.objects.select_related("path__goal__profile"), pk=pk, path__goal__profile__user=request.user)
    request.goal = step.path.goal
    return step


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


@require_POST
@goal_view
def weekly_hours(request, goal):
    form = WeeklyHoursForm(request.POST, instance=goal)
    if form.is_valid():
        form.save()
        messages.success(request, f"Availability set to {goal.weekly_hours} h/week. Estimates updated; the plan itself did not change.")
    else:
        messages.error(request, "Enter between 1 and 60 hours per week.")
    return redirect("learning_path", goal.pk)
