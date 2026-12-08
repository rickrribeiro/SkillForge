"""Django settings for SkillForge.

Local-first: SQLite, no external services except the optional OpenAI
connection. Secrets never live in this file or in the database.
"""

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Runtime state that must never be committed (secret key, OAuth credentials,
# the SQLite database). The whole folder is git-ignored.
VAR_DIR = Path(os.environ.get("SKILLFORGE_VAR_DIR", BASE_DIR / "var"))
VAR_DIR.mkdir(parents=True, exist_ok=True)


def _load_secret_key() -> str:
    if key := os.environ.get("DJANGO_SECRET_KEY"):
        return key
    key_file = VAR_DIR / "secret_key"
    if not key_file.exists():
        key_file.write_text(secrets.token_urlsafe(50))
        key_file.chmod(0o600)
    return key_file.read_text().strip()


SECRET_KEY = _load_secret_key()
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"

# Sign in with ChatGPT requires a loopback redirect on 127.0.0.1, so that is
# the canonical host for this local app.
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "testserver"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "catalog",
    "profiles",
    "planning",
    "ai",
    "learning",
    "career",
    "curriculum",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "ai.context_processors.ai_status",
                "profiles.context_processors.goal_nav",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": VAR_DIR / "skillforge.sqlite3",
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Europe/Berlin"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = VAR_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    # Every handler redacts OAuth codes, tokens and similar query parameters (ai/redact.py).
    "filters": {"redact": {"()": "ai.redact.RedactFilter"}},
    "formatters": {"django.server": {"()": "django.utils.log.ServerFormatter", "format": "[{server_time}] {message}", "style": "{"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "filters": ["redact"]},
        "django.server": {"class": "logging.StreamHandler", "formatter": "django.server", "filters": ["redact"]},
    },
    "loggers": {
        # Never log request bodies or headers of the AI client: they carry tokens.
        "skillforge": {"handlers": ["console"], "level": "INFO"},
        # runserver's access log prints the full request line, including the OAuth callback query.
        "django.server": {"handlers": ["django.server"], "level": "INFO", "propagate": False},
        "django": {"handlers": ["console"], "level": "INFO"},
        "httpx": {"level": "WARNING"},
        "openai": {"level": "WARNING"},
    },
}

# --- AI engine -------------------------------------------------------------
# "openai" uses the account connected with Sign in with ChatGPT.
# "fake" returns deterministic canned responses (tests, offline evaluation).
SKILLFORGE_AI_ENGINE = os.environ.get("SKILLFORGE_AI_ENGINE", "openai")
SKILLFORGE_AI_TIMEOUT_SECONDS = float(os.environ.get("SKILLFORGE_AI_TIMEOUT", "120"))
SKILLFORGE_AI_MAX_ATTEMPTS = 2
SKILLFORGE_OPENAI_CREDENTIALS_FILE = VAR_DIR / "openai_credentials.json"
