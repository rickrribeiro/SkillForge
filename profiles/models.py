from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from catalog.models import Skill


class LearnerProfile(models.Model):
    class GoalType(models.TextChoices):
        NEW_STACK = "new_stack", "Learn a new stack"
        NEW_ROLE = "new_role", "Move into a new role"
        PROJECT = "project", "Build a specific project"
        SPECIALIZATION = "specialization", "Deepen a specialization"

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
    goal_type = models.CharField(max_length=20, choices=GoalType, default=GoalType.NEW_STACK)
    goal = models.TextField(blank=True, help_text="What you want to be able to do.")
    target_skills = models.ManyToManyField(
        Skill,
        blank=True,
        related_name="targeted_by",
        help_text="Skills from the graph the goal is about (optional, helps the analysis).",
    )
    weekly_hours = models.DecimalField(
        max_digits=4,
        decimal_places=1,
        default=6,
        validators=[MinValueValidator(1), MaxValueValidator(60)],
    )
    preferences = models.TextField(blank=True, help_text="How you like to learn.")
    constraints = models.TextField(blank=True, help_text="Deadlines, tools you must use, limits.")
    # Editable briefing produced by the optional interview (extension E1).
    briefing = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Profile of {self.user}"

    @property
    def has_goal(self) -> bool:
        return bool(self.goal.strip())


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
