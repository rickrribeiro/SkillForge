from contextlib import nullcontext

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from ai.engine import ai_available
from ai.errors import AIError
from ai.locks import AlreadyRunning, running, single_flight, tell_busy
from catalog.models import Skill
from learning.rendering import render_markdown
from planning import overview
from profiles import goals as goal_service
from profiles import interview as interview_service
from profiles.forms import (
    DeclaredSkillForm,
    GoalForm,
    ProfileForm,
    RenameGoalForm,
    SkillLevelForm,
)
from profiles.goals import goal_view
from profiles.models import DeclaredSkill, Interview, LearningGoal
from profiles.services import declare_skill, get_or_create_profile, grouped_skills


def signup(request):
    form = UserCreationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        return redirect("profile")
    return render(request, "registration/signup.html", {"form": form})


# --- developer profile (global) ----------------------------------------------


@login_required
def profile_edit(request):
    profile = get_or_create_profile(request.user)
    form = ProfileForm(request.POST or None, instance=profile)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Profile saved. Existing goals keep their analyses until you re-run them.")
        return redirect("profile")
    return render(
        request,
        "profiles/profile.html",
        {
            "form": form,
            "profile": profile,
            "skill_form": DeclaredSkillForm(),
            "skill_groups": grouped_skills(profile),
            "skill_names": Skill.objects.visible_to(request.user).values_list("name", flat=True),
            "goal_count": profile.goals.exclude(status=LearningGoal.Status.ARCHIVED).count(),
        },
    )


def _skills_partial(request, profile, skill_form=None):
    # Declared skills are part of the profile: mark it changed so goals can offer a re-analysis.
    profile.save(update_fields=["updated_at"])
    return render(
        request,
        "profiles/partials/skill_list.html",
        {"profile": profile, "skill_groups": grouped_skills(profile), "skill_form": skill_form or DeclaredSkillForm()},
    )


@login_required
@require_POST
def skill_add(request):
    profile = get_or_create_profile(request.user)
    form = DeclaredSkillForm(request.POST)
    if form.is_valid():
        declare_skill(profile, **form.cleaned_data)
        form = None
    return _skills_partial(request, profile, form)


@login_required
@require_POST
def skill_update(request, pk):
    declared = get_object_or_404(DeclaredSkill, pk=pk, profile__user=request.user)
    form = SkillLevelForm(request.POST, instance=declared)
    if form.is_valid():
        form.save()
    return _skills_partial(request, declared.profile)


@login_required
@require_POST
def skill_remove(request, pk):
    declared = get_object_or_404(DeclaredSkill, pk=pk, profile__user=request.user)
    profile = declared.profile
    declared.delete()
    return _skills_partial(request, profile)


# --- My Learning ----------------------------------------------------------------


@login_required
def my_learning(request):
    profile = get_or_create_profile(request.user)
    goals = list(profile.goals.prefetch_related("target_skills"))
    active = [overview.summarize(g) for g in goals if not g.is_archived]
    return render(
        request,
        "profiles/my_learning.html",
        {
            "profile": profile,
            "active": active,
            "archived": [g for g in goals if g.is_archived],
            "current_id": profile.active_goal_id,
            "jobs": profile.jobs.select_related("goal"),
        },
    )


@login_required
def goal_create(request):
    form = GoalForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        goal = goal_service.create_goal(request.user, **form.cleaned_data)
        messages.success(request, f"“{goal.name}” created. It has its own interview, analysis, plan and progress.")
        return redirect("goal_overview", goal.pk)
    return render(request, "profiles/goal_form.html", {
        "form": form,
        "has_skills": get_or_create_profile(request.user).skills.exists(),
        "hour_presets": [3, 6, 10],
    })


@goal_view
def goal_overview(request, goal):
    form = GoalForm(request.POST or None, instance=goal, user=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Goal saved. Re-run its gap analysis when you want the plan to reflect the change.")
        return redirect("goal_overview", goal.pk)
    return render(
        request,
        "profiles/goal_overview.html",
        {
            "goal": goal,
            "form": form,
            "summary": overview.summarize(goal),
            "recommendation": interview_service.recommend(goal) if goal.has_goal else None,
        },
    )


@require_POST
@goal_view
def goal_rename(request, goal):
    form = RenameGoalForm(request.POST, instance=goal)
    if form.is_valid() and form.cleaned_data["name"].strip():
        form.save()
        messages.success(request, "Renamed.")
    if request.POST.get("back") == "overview":
        return redirect("goal_overview", goal.pk)
    return redirect("my_learning")


@require_POST
@goal_view
def goal_status(request, goal):
    action = request.POST.get("action", "")
    if goal_service.change_status(goal, action):
        messages.success(request, f"“{goal.name}” is now {goal.get_status_display().lower()}.")
    else:
        messages.error(request, "That change is not possible from the current status.")
    return redirect("my_learning")


@login_required
@require_POST
def goal_switch(request):
    goal = goal_service.own_goal(request.user, request.POST.get("goal"))
    goal_service.remember(goal)
    return redirect("goal_overview", goal.pk)


# --- interview (extension E1), per goal -------------------------------------------

AI_ACTIONS = {"start", "answer", "skip", "retry", "finish"}


def _open_interview(goal):
    return goal.interviews.exclude(status=Interview.Status.SAVED).first()


@goal_view
def interview_page(request, goal):
    current = _open_interview(goal)
    return render(
        request,
        "profiles/interview.html",
        {
            "goal": goal,
            "interview": current,
            "recommendation": interview_service.recommend(goal),
            "ai_ready": ai_available(),
            "manual_draft": interview_service.manual_briefing(current) if current else "",
            "granularities": LearningGoal.Granularity.choices,
            "in_flight": running(f"interview:{goal.pk}"),
            "briefing_html": render_markdown(goal.briefing) if goal.briefing else "",
        },
    )


@require_POST
@goal_view
def interview_action(request, goal):
    current = _open_interview(goal)
    action = request.POST.get("action")
    try:
        guard = single_flight(f"interview:{goal.pk}", "The interviewer") if action in AI_ACTIONS else nullcontext()
        with guard:
            if action == "start":
                if current:
                    current.delete()
                interview_service.start(goal)
            elif action in ("answer", "skip") and current:
                text = request.POST.get("answer", "")[:2000]
                if not current.pending_question:
                    messages.warning(request, "This question was already answered.")
                elif action == "answer" and not text.strip():
                    messages.error(request, "Write an answer, pick a suggestion, or skip the question.")
                else:
                    interview_service.answer(current, text, skipped=action == "skip")
            elif action == "retry" and current and not current.pending_question:
                interview_service.retry(current)
            elif action == "finish" and current:
                interview_service.finish(current)
            elif action == "save" and current:
                interview_service.save_briefing(
                    current, request.POST.get("briefing", "")[:6000], request.POST.get("granularity", "")
                )
                messages.success(request, "Briefing saved. The gap analysis and planner will use it.")
                return redirect("gap_analysis", goal.pk)
            elif action == "manual":
                current = current or Interview.objects.create(goal=goal, status=Interview.Status.FINISHED)
                current.status = Interview.Status.FINISHED
                current.briefing = current.briefing or interview_service.manual_briefing(current)
                current.save()
            elif action == "discard" and current:
                current.delete()
                messages.success(request, "Interview discarded. Your goal did not change.")
    except AlreadyRunning as exc:
        tell_busy(request, exc)
    except AIError as exc:
        messages.error(request, f"The interviewer failed: {exc.user_message} Your answers are kept.")
    return redirect("profile_interview", goal.pk)
