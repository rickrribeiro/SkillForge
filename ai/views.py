import logging

import httpx
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from ai import siwc
from ai.forms import AISettingsForm
from ai.models import AIRun, AISettings

logger = logging.getLogger("skillforge.ai")


@login_required
def settings_view(request):
    ai_settings = AISettings.load()
    connection = siwc.current_connection()
    models, models_error = [], ""
    if connection:
        try:
            models = siwc.list_models()
        except (httpx.HTTPError, siwc.SessionExpired) as exc:
            models_error = f"Could not list models ({type(exc).__name__})."
    form = AISettingsForm(request.POST or None, instance=ai_settings, models=models)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "AI settings saved.")
        return redirect("ai_settings")
    return render(
        request,
        "ai/settings.html",
        {
            "form": form,
            "connection": connection,
            "models_error": models_error,
            "engine": settings.SKILLFORGE_AI_ENGINE,
            "on_loopback": request.get_host().split(":")[0] == "127.0.0.1",
            "runs": AIRun.objects.filter(user=request.user)[:15],
        },
    )


@login_required
@require_POST
def openai_connect(request):
    host = request.get_host()
    if host.split(":")[0] != "127.0.0.1":
        messages.error(request, "Open SkillForge at http://127.0.0.1:<port> to connect ChatGPT.")
        return redirect("ai_settings")
    url, pending = siwc.begin_authorization(f"http://{host}{siwc.CALLBACK_PATH}")
    request.session["siwc_pending"] = pending
    return redirect(url)


@login_required
def openai_callback(request):
    pending = request.session.pop("siwc_pending", None)
    try:
        connection = siwc.complete_authorization(pending, request.GET.dict())
    except siwc.SignInError as exc:
        messages.error(request, str(exc))
        return redirect("ai_settings")
    if connection.plan_usage:
        messages.success(request, "ChatGPT connected. You're using your ChatGPT plan.")
    else:
        messages.warning(
            request, "Signed in, but plan usage was not granted. AI features stay off."
        )
    return redirect("ai_settings")


@login_required
@require_POST
def openai_disconnect(request):
    if siwc.disconnect():
        messages.success(request, "Disconnected and access revoked.")
    else:
        messages.warning(
            request,
            "Local tokens removed, but revocation was not confirmed. "
            "You can also disconnect SkillForge in ChatGPT settings.",
        )
    return redirect("ai_settings")
