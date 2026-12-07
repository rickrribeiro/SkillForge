from django.db import models

from catalog.models import Skill
from profiles.models import LearnerProfile


class Source(models.TextChoices):
    AI = "ai", "AI"
    FALLBACK = "fallback", "Fallback (skill graph, no AI)"


class GapAnalysis(models.Model):
    """Snapshot of what the goal requires compared with the profile."""

    profile = models.ForeignKey(LearnerProfile, on_delete=models.CASCADE, related_name="analyses")
    source = models.CharField(max_length=10, choices=Source)
    goal_snapshot = models.TextField()
    goal_interpretation = models.TextField(blank=True)
    summary = models.TextField(blank=True)
    is_current = models.BooleanField(default=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["profile"],
                condition=models.Q(is_current=True),
                name="one_current_analysis_per_profile",
            )
        ]

    def __str__(self):
        return f"Gap analysis {self.pk} for {self.profile.user}"

    @property
    def is_fallback(self) -> bool:
        return self.source == Source.FALLBACK


class RequiredSkill(models.Model):
    class Status(models.TextChoices):
        KNOWN = "known", "Already covered"
        TRANSFERABLE = "transferable", "Partly transferable"
        GAP = "gap", "Gap"

    class Importance(models.TextChoices):
        CORE = "core", "Core"
        SUPPORTING = "supporting", "Supporting"

    analysis = models.ForeignKey(GapAnalysis, on_delete=models.CASCADE, related_name="required")
    skill = models.ForeignKey(Skill, on_delete=models.CASCADE, related_name="+")
    status = models.CharField(max_length=12, choices=Status)
    importance = models.CharField(max_length=10, choices=Importance, default=Importance.CORE)
    rationale = models.TextField(blank=True)
    transfers_from = models.ManyToManyField(Skill, blank=True, related_name="+")
    transfer_note = models.TextField(blank=True)
    edited_by_learner = models.BooleanField(default=False)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]
        constraints = [
            models.UniqueConstraint(fields=["analysis", "skill"], name="unique_required_skill")
        ]

    def __str__(self):
        return f"{self.skill} ({self.status})"

    @property
    def needs_learning(self) -> bool:
        return self.status != self.Status.KNOWN


class Prerequisite(models.Model):
    """A pedagogical dependency valid for this analysis only (not the taxonomy)."""

    analysis = models.ForeignKey(GapAnalysis, on_delete=models.CASCADE, related_name="prerequisites")
    skill = models.ForeignKey(Skill, on_delete=models.CASCADE, related_name="+")
    requires = models.ForeignKey(Skill, on_delete=models.CASCADE, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["analysis", "skill", "requires"], name="unique_prerequisite")
        ]
