from django.db import models

from catalog.models import Skill
from profiles.models import LearningGoal


class Source(models.TextChoices):
    AI = "ai", "AI"
    FALLBACK = "fallback", "Fallback (skill graph, no AI)"


class GapAnalysis(models.Model):
    """Snapshot of what the goal requires compared with the profile."""

    goal = models.ForeignKey(LearningGoal, on_delete=models.CASCADE, related_name="analyses")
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
                fields=["goal"],
                condition=models.Q(is_current=True),
                name="one_current_analysis_per_goal",
            )
        ]

    def __str__(self):
        return f"Gap analysis {self.pk} for {self.goal}"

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


class LearningPath(models.Model):
    """One version of the learner's plan. Older versions are kept as snapshots."""

    goal = models.ForeignKey(LearningGoal, on_delete=models.CASCADE, related_name="paths")
    analysis = models.ForeignKey(GapAnalysis, on_delete=models.CASCADE, related_name="paths")
    version = models.PositiveIntegerField()
    source = models.CharField(max_length=10, choices=Source)
    title = models.CharField(max_length=200)
    overview = models.TextField(blank=True)
    change_reason = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(fields=["goal", "version"], name="unique_goal_path_version"),
            models.UniqueConstraint(
                fields=["goal"], condition=models.Q(is_active=True), name="one_active_path_per_goal"
            ),
        ]

    def __str__(self):
        return f"{self.title} (v{self.version})"

    @property
    def is_fallback(self) -> bool:
        return self.source == Source.FALLBACK


class PathModule(models.Model):
    path = models.ForeignKey(LearningPath, on_delete=models.CASCADE, related_name="modules")
    order = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=200)
    objective = models.TextField(blank=True)

    class Meta:
        ordering = ["order"]


class Step(models.Model):
    class Kind(models.TextChoices):
        FOUNDATION = "foundation", "Foundation"
        WORKSHOP = "workshop", "Workshop"
        PROJECT = "project", "Project"
        ASSESSMENT = "assessment", "Assessment"
        REVIEW = "review", "Review"

    class Autonomy(models.TextChoices):
        GUIDED = "guided", "Guided practice"
        ASSISTED = "assisted", "Application with help"
        INDEPENDENT = "independent", "Independent application"
        DEFENSE = "defense", "Technical defence"

    class Status(models.TextChoices):
        TODO = "todo", "To do"
        IN_PROGRESS = "in_progress", "In progress"
        DONE = "done", "Done"

    path = models.ForeignKey(LearningPath, on_delete=models.CASCADE, related_name="steps")
    module = models.ForeignKey(PathModule, on_delete=models.CASCADE, related_name="steps")
    # Stable identity across plan versions; progress follows the key when the meaning holds.
    key = models.SlugField(max_length=80)
    order = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=12, choices=Kind, default=Kind.FOUNDATION)
    title = models.CharField(max_length=200)
    objective = models.TextField()
    rationale = models.TextField(blank=True)
    outcome = models.TextField(blank=True)
    practice = models.TextField(blank=True)
    completion_criteria = models.JSONField(default=list)
    # Set by hierarchical planning; empty for steps from the direct planner.
    central_question = models.TextField(blank=True)
    autonomy = models.CharField(max_length=12, choices=Autonomy, blank=True)
    deliverables = models.JSONField(default=list, blank=True)
    effort_hours = models.DecimalField(max_digits=5, decimal_places=1)
    skills = models.ManyToManyField(Skill, blank=True, related_name="+")
    prerequisites = models.ManyToManyField("self", symmetrical=False, blank=True, related_name="unlocks")
    status = models.CharField(max_length=12, choices=Status, default=Status.TODO)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    carried_from = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        help_text="Same step in the previous plan version, when progress was carried over.",
    )
    needs_recheck = models.BooleanField(
        default=False, help_text="Was done before, but its objective changed substantially."
    )

    class Meta:
        ordering = ["order"]
        constraints = [models.UniqueConstraint(fields=["path", "key"], name="unique_step_key")]

    def __str__(self):
        return self.title

    @property
    def is_done(self) -> bool:
        return self.status == self.Status.DONE

    def lineage(self) -> list["Step"]:
        """This step and its equivalent predecessors in earlier plan versions."""
        chain, step = [], self
        while step is not None and len(chain) < 50:
            chain.append(step)
            step = step.carried_from
        return chain


class StepNote(models.Model):
    """Difficulties and notes recorded by the learner. Kept when the plan changes."""

    class Kind(models.TextChoices):
        DIFFICULTY = "difficulty", "Difficulty"
        NOTE = "note", "Note"

    step = models.ForeignKey(Step, on_delete=models.CASCADE, related_name="notes")
    kind = models.CharField(max_length=12, choices=Kind, default=Kind.DIFFICULTY)
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class PathProposal(models.Model):
    """A validated, not yet applied plan change, shown to the learner as a diff."""

    goal = models.ForeignKey(LearningGoal, on_delete=models.CASCADE, related_name="proposals")
    base_path = models.ForeignKey(LearningPath, null=True, on_delete=models.CASCADE, related_name="+")
    analysis = models.ForeignKey(GapAnalysis, on_delete=models.CASCADE, related_name="+")
    source = models.CharField(max_length=10, choices=Source)
    reason = models.TextField(blank=True)
    payload = models.JSONField()
    diff = models.JSONField(default=dict)
    # Hierarchical planning: the approved map it was composed from, and how (K → steps, links, phases).
    curriculum_map = models.ForeignKey(
        "curriculum.CurriculumMap", null=True, blank=True, on_delete=models.SET_NULL, related_name="proposals"
    )
    manifest = models.JSONField(default=dict, blank=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    discarded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def is_open(self) -> bool:
        return self.applied_at is None and self.discarded_at is None
