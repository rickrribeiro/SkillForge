from django.db import models

from planning.models import Step


class Lesson(models.Model):
    """A generated masterclass for one step. Versions are kept; one is current."""

    step = models.ForeignKey(Step, on_delete=models.CASCADE, related_name="lessons")
    version = models.PositiveSmallIntegerField(default=1)
    is_current = models.BooleanField(default=True)
    central_question = models.CharField(max_length=300)
    content_markdown = models.TextField()
    focus = models.CharField(
        max_length=500, blank=True, help_text="Learner's request when regenerated (e.g. explain differently)."
    )
    prompt_version = models.CharField(max_length=20, blank=True)
    model = models.CharField(max_length=100, blank=True)
    based_on = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        help_text="Set when this version was composed from another by applying accepted review proposals.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version"]

    def __str__(self):
        return f"Lesson v{self.version}: {self.central_question}"


class Explanation(models.Model):
    """A focused complementary explanation of one difficulty. It never replaces the lesson."""

    class Source(models.TextChoices):
        LEARNER = "learner", "Asked by you"
        ADAPTATION = "adaptation", "From exercise evidence"

    step = models.ForeignKey(Step, on_delete=models.CASCADE, related_name="explanations")
    lesson = models.ForeignKey(Lesson, null=True, on_delete=models.SET_NULL, related_name="explanations")
    source = models.CharField(max_length=12, choices=Source, default=Source.LEARNER)
    request = models.TextField(help_text="The concept, passage or difficulty the learner asked about.")
    title = models.CharField(max_length=200)
    content_markdown = models.TextField()
    prompt_version = models.CharField(max_length=20, blank=True)
    model = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class Exercise(models.Model):
    class Kind(models.TextChoices):
        CONCEPTUAL = "conceptual", "Conceptual question"
        SCENARIO = "scenario", "Scenario analysis"
        CODE_READING = "code_reading", "Code reading"
        IMPLEMENTATION = "implementation", "Implementation"
        DEBUGGING = "debugging", "Diagnose the problem"
        DECISION = "decision", "Justify a decision"

    # Kinds whose correct, unaided answer shows *application*, not only understanding.
    APPLICATION_KINDS = {Kind.CODE_READING, Kind.IMPLEMENTATION, Kind.DEBUGGING}

    step = models.ForeignKey(Step, on_delete=models.CASCADE, related_name="exercises")
    order = models.PositiveSmallIntegerField(default=0)
    kind = models.CharField(max_length=16, choices=Kind)
    title = models.CharField(max_length=200)
    prompt_markdown = models.TextField()
    criteria = models.JSONField(default=list, help_text="What a good answer must show.")
    hint = models.TextField(blank=True)
    # Never sent to the page until the learner explicitly reveals it.
    reference_answer = models.TextField()
    focus = models.CharField(max_length=300, blank=True, help_text="Difficulty this exercise targets, if any.")
    hint_revealed_at = models.DateTimeField(null=True, blank=True)
    solution_revealed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return self.title

    @property
    def is_application(self) -> bool:
        return self.kind in self.APPLICATION_KINDS


class Attempt(models.Model):
    """An immutable answer plus its assessment."""

    class Condition(models.TextChoices):
        INDEPENDENT = "independent", "Independent"
        WITH_HINT = "with_hint", "With a hint"
        RETRY = "retry", "Retry"
        SOLUTION_SEEN = "solution_seen", "After seeing the solution"

    class Verdict(models.TextChoices):
        CORRECT = "correct", "Correct"
        PARTIAL = "partial", "Partial understanding"
        GAP = "gap", "Gap identified"
        INSUFFICIENT = "insufficient", "Not enough evidence"

    exercise = models.ForeignKey(Exercise, on_delete=models.CASCADE, related_name="attempts")
    answer = models.TextField()
    condition = models.CharField(max_length=14, choices=Condition)
    verdict = models.CharField(max_length=12, choices=Verdict)
    criteria_results = models.JSONField(default=list)  # [{criterion, result: met|partial|not_met, evidence}]
    feedback = models.TextField()
    misconception = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def counts_as_independent_evidence(self) -> bool:
        return self.condition == self.Condition.INDEPENDENT and self.verdict == self.Verdict.CORRECT


class Adaptation(models.Model):
    """A small, evidence-based change the system proposes; applied only if the learner accepts."""

    class Kind(models.TextChoices):
        REVIEW = "review", "Targeted review"
        ALTERNATIVE_EXPLANATION = "alternative_explanation", "Alternative explanation"
        EXTRA_EXERCISE = "extra_exercise", "Extra exercise"
        PREREQUISITE = "prerequisite", "Revisit a prerequisite"
        REMEDIAL_STEP = "remedial_step", "Add a focused step to the plan"
        REASSESS = "reassess", "Assess again"

    class Status(models.TextChoices):
        PROPOSED = "proposed", "Proposed"
        ACCEPTED = "accepted", "Accepted"
        DISMISSED = "dismissed", "Dismissed"

    step = models.ForeignKey(Step, on_delete=models.CASCADE, related_name="adaptations")
    # The evidence behind the suggestion: an exercise attempt, or a technical interview (never both).
    attempt = models.ForeignKey(Attempt, null=True, blank=True, on_delete=models.CASCADE, related_name="adaptations")
    interview = models.ForeignKey(
        "career.InterviewSession", null=True, blank=True, on_delete=models.CASCADE, related_name="adaptations"
    )
    kind = models.CharField(max_length=24, choices=Kind)
    difficulty = models.CharField(max_length=300)
    rationale = models.TextField()
    payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.PROPOSED)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class TutorMessage(models.Model):
    """One turn of the contextual tutor conversation on a step. Never counted as evidence."""

    class Role(models.TextChoices):
        LEARNER = "learner", "You"
        TUTOR = "tutor", "Tutor"

    step = models.ForeignKey(Step, on_delete=models.CASCADE, related_name="tutor_messages")
    role = models.CharField(max_length=8, choices=Role)
    text = models.TextField()
    model = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]


class Flashcard(models.Model):
    """One recall prompt about a step. Scheduling is deterministic (learning/srs.py)."""

    class Source(models.TextChoices):
        AI = "ai", "Suggested from the lesson"
        LEARNER = "learner", "Written by you"

    step = models.ForeignKey(Step, on_delete=models.CASCADE, related_name="flashcards")
    front = models.TextField()
    back = models.TextField()
    source = models.CharField(max_length=8, choices=Source, default=Source.LEARNER)
    due_at = models.DateTimeField()
    interval_days = models.FloatField(default=0)
    ease = models.FloatField(default=2.5)
    reps = models.PositiveIntegerField(default=0)
    lapses = models.PositiveIntegerField(default=0)
    last_reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_at", "id"]

    def __str__(self):
        return self.front[:60]


class Review(models.Model):
    class Grade(models.TextChoices):
        AGAIN = "again", "Again"
        HARD = "hard", "Hard"
        GOOD = "good", "Good"
        EASY = "easy", "Easy"

    card = models.ForeignKey(Flashcard, on_delete=models.CASCADE, related_name="reviews")
    grade = models.CharField(max_length=5, choices=Grade)
    interval_before = models.FloatField()
    interval_after = models.FloatField()
    reviewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-reviewed_at"]


class LessonReview(models.Model):
    """One specialist's review of one exact lesson version. Findings are proposals, never edits."""

    class Status(models.TextChoices):
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    lesson = models.ForeignKey(Lesson, on_delete=models.CASCADE, related_name="reviews")
    specialist = models.CharField(max_length=20)
    status = models.CharField(max_length=10, choices=Status)
    summary = models.TextField(blank=True)
    failure = models.CharField(max_length=300, blank=True)
    prompt_version = models.CharField(max_length=20, blank=True)
    model = models.CharField(max_length=100, blank=True)
    input_tokens = models.PositiveIntegerField(null=True, blank=True)
    output_tokens = models.PositiveIntegerField(null=True, blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class ReviewFinding(models.Model):
    class Severity(models.TextChoices):
        CRITICAL = "critical", "Critical"
        IMPORTANT = "important", "Important"
        IMPROVEMENT = "improvement", "Improvement"

    class Operation(models.TextChoices):
        INSERT_BEFORE = "insert_before_section", "Insert before section"
        INSERT_AFTER = "insert_after_section", "Insert after section"
        REPLACE = "replace", "Replace passage"
        REMOVE = "remove", "Remove passage"
        RECOMMEND = "recommend", "Recommendation only"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        APPLIED = "applied", "Applied"
        REJECTED = "rejected", "Rejected"
        INVALID = "invalid", "Not applicable"

    review = models.ForeignKey(LessonReview, on_delete=models.CASCADE, related_name="findings")
    ref = models.CharField(max_length=10)
    category = models.CharField(max_length=60)
    severity = models.CharField(max_length=12, choices=Severity)
    section = models.CharField(max_length=300, blank=True)
    evidence = models.TextField(blank=True)
    evidence_found = models.BooleanField(default=True)
    problem = models.TextField()
    rationale = models.TextField(blank=True)
    proposal = models.TextField(blank=True)
    operation = models.CharField(max_length=24, choices=Operation)
    anchor = models.TextField(blank=True)
    content_markdown = models.TextField(blank=True)
    verification = models.CharField(max_length=24, blank=True)
    affects_exercises = models.BooleanField(default=False)
    status = models.CharField(max_length=10, choices=Status, default=Status.OPEN)
    invalid_reason = models.CharField(max_length=300, blank=True)
    applied_to = models.ForeignKey(Lesson, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["review", "id"]

    VERIFICATION_LABELS = {
        "needs_external_check": "Needs external check",
        "version_dependent": "Version-dependent",
        "possibly_outdated": "Possibly outdated",
    }

    @property
    def changes_lesson(self) -> bool:
        return self.operation != self.Operation.RECOMMEND

    @property
    def verification_label(self) -> str:
        return self.VERIFICATION_LABELS.get(self.verification, "")
