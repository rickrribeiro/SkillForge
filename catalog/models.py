from django.conf import settings
from django.db import models
from django.utils.text import slugify


class SkillQuerySet(models.QuerySet):
    def visible_to(self, user):
        """Official and shared skills, plus extended skills the user created."""
        return self.filter(models.Q(owner__isnull=True) | models.Q(owner=user))


class Skill(models.Model):
    """A node of the skill graph.

    Official skills mirror ``skills.json`` and keep their original id in
    ``official_id``. Extended skills (added by a learner or proposed by the AI
    for a goal, e.g. "Go concurrency") get a ``x-`` key so they can never be
    mistaken for official ones.

    ``parent`` is the taxonomy *category* from ``parent_id``; it is not a
    learning prerequisite. Pedagogical prerequisites are contextual and live
    in the planning app.
    """

    class Kind(models.TextChoices):
        OFFICIAL = "official", "Official"
        EXTENDED = "extended", "Extended"

    class Origin(models.TextChoices):
        TAXONOMY = "taxonomy", "Skill graph"
        LEARNER = "learner", "Added by learner"
        AI = "ai", "Proposed by AI"

    key = models.CharField(max_length=80, unique=True)
    official_id = models.PositiveIntegerField(unique=True, null=True, blank=True)
    name = models.CharField(max_length=120)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children"
    )
    kind = models.CharField(max_length=10, choices=Kind, default=Kind.EXTENDED)
    origin = models.CharField(max_length=10, choices=Origin, default=Origin.LEARNER)
    description = models.TextField(blank=True)
    # Extended skills added by a learner are private to them; null = shared.
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = SkillQuerySet.as_manager()

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(kind="official", official_id__isnull=False)
                    | models.Q(kind="extended", official_id__isnull=True)
                ),
                name="official_skills_have_official_id",
            )
        ]

    def __str__(self):
        return self.name

    @property
    def is_official(self) -> bool:
        return self.kind == self.Kind.OFFICIAL

    @staticmethod
    def official_key(official_id: int) -> str:
        return str(official_id)

    @staticmethod
    def extended_key(name: str) -> str:
        return f"x-{slugify(name)[:70]}"



