from django.conf import settings

from ai import siwc
from ai.models import AISettings


def ai_status(request):
    if not request.user.is_authenticated:
        return {}
    ai_settings = AISettings.load()
    fake = settings.SKILLFORGE_AI_ENGINE == "fake"
    connection = None if fake else siwc.current_connection()
    return {
        "ai_status": {
            "fake": fake,
            "outage_simulated": ai_settings.simulate_outage,
            "ready": fake or (connection is not None and bool(ai_settings.model)),
            "label": "fake engine" if fake else (ai_settings.model or "no model"),
        }
    }
