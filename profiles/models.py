from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from catalog.models import Skill


class LearnerProfile(models.Model):
    """Who the developer is today. Shared by all of their learning goals."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile"
    )
    current_role = models.CharField(max_length=120, blank=True)
    years_experience = models.PositiveSmallIntegerField(
        default=0, validators=[MaxValueValidator(50)]
    )
    experience_summary = models.TextField(
        blank=True, help_text="What you have built, where and with what."
    )
    preferences = models.TextField(blank=True, help_text="How you generally like to learn.")
    # The goal the workspace opens by default. Context pages always name their goal in the URL.
    active_goal = models.ForeignKey(
        "LearningGoal", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Profile of {self.user}"


class LearningGoal(models.Model):
    """One independent learning journey: its own goal, interview, analysis, plan and evidence."""

    class GoalType(models.TextChoices):
        NEW_STACK = "new_stack", "Learn a new stack"
        NEW_ROLE = "new_role", "Move into a new role"
        PROJECT = "project", "Build a specific project"
        SPECIALIZATION = "specialization", "Deepen a specialization"

    class Granularity(models.TextChoices):
        FOCUSED = "focused", "Focused — only what the goal needs"
        BALANCED = "balanced", "Balanced"
        EXTENSIVE = "extensive", "Extensive — broader and deeper"

    class Status(models.TextChoices):
        PLANNING = "planning", "Planning"
        IN_PROGRESS = "in_progress", "In progress"
        PAUSED = "paused", "Paused"
        COMPLETED = "completed", "Completed"
        ARCHIVED = "archived", "Archived"

    profile = models.ForeignKey(LearnerProfile, on_delete=models.CASCADE, related_name="goals")
    name = models.CharField(max_length=120)
    status = models.CharField(max_length=12, choices=Status, default=Status.PLANNING)
    goal_type = models.CharField(max_length=20, choices=GoalType, default=GoalType.NEW_STACK)
    goal = models.TextField(blank=True, help_text="What you want to be able to do.")
    target_skills = models.ManyToManyField(
        Skill,
        blank=True,
        related_name="targeted_by_goals",
        help_text="Skills from the graph the goal is about (optional, helps the analysis).",
    )
    weekly_hours = models.DecimalField(
        max_digits=4,
        decimal_places=1,
        default=6,
        validators=[MinValueValidator(1), MaxValueValidator(60)],
    )
    preferences = models.TextField(blank=True, help_text="How you want to learn for this goal.")
    constraints = models.TextField(blank=True, help_text="Deadlines, tools you must use, limits.")
    granularity = models.CharField(max_length=10, choices=Granularity, default=Granularity.BALANCED)
    # Editable briefing produced by the optional interview (extension E1), confirmed by the learner.
    briefing = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return self.name

    @property
    def user(self):
        return self.profile.user

    @property
    def has_goal(self) -> bool:
        return bool(self.goal.strip())

    @property
    def all_preferences(self) -> str:
        """General preferences from the profile, then the ones specific to this goal."""
        return " ".join(p.strip() for p in (self.profile.preferences, self.preferences) if p.strip())

    @property
    def is_archived(self) -> bool:
        return self.status == self.Status.ARCHIVED


class DeclaredSkill(models.Model):
    """A skill the learner *says* they have. Never treated as demonstrated."""

    class Level(models.IntegerChoices):
        BEGINNER = 1, "Beginner"
        INTERMEDIATE = 2, "Intermediate"
        ADVANCED = 3, "Advanced"
        EXPERT = 4, "Expert"

    profile = models.ForeignKey(LearnerProfile, on_delete=models.CASCADE, related_name="skills")
    skill = models.ForeignKey(Skill, on_delete=models.CASCADE, related_name="declarations")
    level = models.PositiveSmallIntegerField(choices=Level, default=Level.INTERMEDIATE)
    years = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(50)])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-level", "skill__name"]
        constraints = [
            models.UniqueConstraint(fields=["profile", "skill"], name="unique_declared_skill")
        ]

    def __str__(self):
        return f"{self.skill} ({self.get_level_display()})"


class Interview(models.Model):
    """Optional adaptive interview before planning. Turns are kept as a small JSON list."""

    MAX_QUESTIONS = 6

    class Status(models.TextChoices):
        ACTIVE = "active", "In progress"
        FINISHED = "finished", "Briefing ready"
        SAVED = "saved", "Briefing saved"

    goal = models.ForeignKey(LearningGoal, on_delete=models.CASCADE, related_name="interviews")
    status = models.CharField(max_length=10, choices=Status, default=Status.ACTIVE)
    # [{"role": "interviewer", "text", "why", "suggestions"} | {"role": "learner", "text", "skipped"}]
    turns = models.JSONField(default=list)
    briefing = models.TextField(blank=True)
    suggested_granularity = models.CharField(max_length=10, blank=True)
    open_assumptions = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def questions_asked(self) -> int:
        return sum(1 for t in self.turns if t["role"] == "interviewer")

    @property
    def pending_question(self) -> dict | None:
        if self.status == self.Status.ACTIVE and self.turns and self.turns[-1]["role"] == "interviewer":
            return self.turns[-1]
        return None
