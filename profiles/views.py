from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from ai.engine import ai_available
from ai.errors import AIError
from catalog.models import Skill
from profiles import interview as interview_service
from profiles.forms import DeclaredSkillForm, ProfileForm, SkillLevelForm
from profiles.models import DeclaredSkill, Interview, LearnerProfile
from profiles.services import declare_skill, get_or_create_profile


def signup(request):
    form = UserCreationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        return redirect("profile")
    return render(request, "registration/signup.html", {"form": form})


@login_required
def profile_edit(request):
    profile = get_or_create_profile(request.user)
    form = ProfileForm(request.POST or None, instance=profile)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Profile saved.")
        return redirect("profile")
    return render(
        request,
        "profiles/profile.html",
        {
            "form": form,
            "profile": profile,
            "skill_form": DeclaredSkillForm(),
            "skill_names": Skill.objects.visible_to(request.user).values_list("name", flat=True),
            "recommendation": interview_service.recommend(profile) if profile.has_goal else None,
        },
    )


def _skills_partial(request, profile, skill_form=None):
    return render(
        request,
        "profiles/partials/skill_list.html",
        {"profile": profile, "skill_form": skill_form or DeclaredSkillForm()},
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


# --- interview (extension E1) ------------------------------------------------


def _open_interview(profile):
    return profile.interviews.exclude(status=Interview.Status.SAVED).first()


@login_required
def interview_page(request):
    profile = get_or_create_profile(request.user)
    current = _open_interview(profile)
    return render(
        request,
        "profiles/interview.html",
        {
            "profile": profile,
            "interview": current,
            "recommendation": interview_service.recommend(profile),
            "ai_ready": ai_available(),
            "manual_draft": interview_service.manual_briefing(current) if current else "",
            "granularities": LearnerProfile.Granularity.choices,
        },
    )


@login_required
@require_POST
def interview_action(request):
    profile = get_or_create_profile(request.user)
    current = _open_interview(profile)
    action = request.POST.get("action")
    try:
        if action == "start":
            if current:
                current.delete()
            interview_service.start(profile)
        elif action in ("answer", "skip") and current:
            text = request.POST.get("answer", "")[:2000]
            if action == "answer" and not text.strip():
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
            return redirect("gap_analysis")
        elif action == "manual":
            current = current or Interview.objects.create(profile=profile, status=Interview.Status.FINISHED)
            current.status = Interview.Status.FINISHED
            current.briefing = current.briefing or interview_service.manual_briefing(current)
            current.save()
        elif action == "discard" and current:
            current.delete()
            messages.success(request, "Interview discarded. Your profile did not change.")
    except AIError as exc:
        messages.error(request, f"The interviewer failed: {exc.user_message} Your answers are kept.")
    return redirect("profile_interview")
