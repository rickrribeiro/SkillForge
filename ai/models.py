from django.conf import settings
from django.db import models

from ai.errors import FailureKind


class AISettings(models.Model):
    """Non-secret, install-wide AI settings. Credentials live in var/, never here."""

    model = models.CharField(max_length=100, blank=True, help_text="Model slug from /v1/models.")
    simulate_outage = models.BooleanField(
        default=False, help_text="Demo switch: every AI call fails as if the service were down."
    )

    class Meta:
        verbose_name_plural = "AI settings"

    @classmethod
    def load(cls) -> "AISettings":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class AIRun(models.Model):
    """One logical AI task (possibly several attempts). Used for indicators and audits."""

    class Status(models.TextChoices):
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    task = models.CharField(max_length=40)
    engine = models.CharField(max_length=20)
    model = models.CharField(max_length=100, blank=True)
    prompt_version = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=10, choices=Status)
    attempts = models.PositiveSmallIntegerField(default=0)
    duration_ms = models.PositiveIntegerField(default=0)
    input_tokens = models.PositiveIntegerField(null=True, blank=True)
    output_tokens = models.PositiveIntegerField(null=True, blank=True)
    output_mode = models.CharField(max_length=20, blank=True, help_text="json_schema or schema_in_instructions")
    failure_kind = models.CharField(max_length=20, choices=FailureKind, blank=True)
    failure_detail = models.CharField(max_length=500, blank=True)
    # Semantic problems that triggered a corrective retry, kept even when the retry succeeded.
    rejected_problems = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.task} {self.status}"


class InFlight(models.Model):
    """One running AI generation per key (e.g. "lesson:12"), shared by every request and process.

    Prevents duplicate generations from double submits, reloads or a second tab.
    A row is abandoned when it is older than any task timeout, or when the
    process that took it no longer exists (the server was stopped or crashed).
    """

    key = models.CharField(max_length=80, unique=True)
    label = models.CharField(max_length=120)
    started_at = models.DateTimeField(auto_now_add=True)
    pid = models.PositiveIntegerField(default=0, help_text="Process holding the guard; 0 if unknown.")

    def __str__(self):
        return self.key
