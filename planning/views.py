from django.contrib.auth.decorators import login_required
from django.shortcuts import render

from profiles.services import get_or_create_profile


@login_required
def dashboard(request):
    profile = get_or_create_profile(request.user)
    return render(request, "planning/dashboard.html", {"profile": profile})


@login_required
def gap_analysis(request):
    return render(request, "planning/gap_analysis.html", {})


@login_required
def learning_path(request):
    return render(request, "planning/learning_path.html", {})
