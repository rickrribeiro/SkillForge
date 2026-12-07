from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from catalog.models import Skill
from profiles.forms import DeclaredSkillForm, ProfileForm, SkillLevelForm
from profiles.models import DeclaredSkill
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
