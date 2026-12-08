"""Career intelligence: a pasted job description, its confirmed requirements, technical
interview sessions and their assessment.

Nothing here is evidence of mastery. Exercise attempts stay the only source of
"understanding / application / autonomy" in the Learning State; interview results are
shown next to them, labelled as what they are.
"""

from django.db import models

from catalog.models import Skill
from profiles.models import LearnerProfile, LearningGoal


class JobOpportunity(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Not analysed"
        EXTRACTED = "extracted", "Requirements to review"
        CONFIRMED = "confirmed", "Requirements confirmed"

    profile = models.ForeignKey(LearnerProfile, on_delete=models.CASCADE, related_name="jobs")
    # The learning goal that prepares for this job, once the learner creates or links one.
    goal = models.OneToOneField(LearningGoal, null=True, blank=True, on_delete=models.SET_NULL, related_name="job")
    label = models.CharField(max_length=120, help_text="Your own name for this opportunity.")
    description = models.TextField(help_text="The job description exactly as pasted. Never rewritten.")
    status = models.CharField(max_length=10, choices=Status, default=Status.DRAFT)
    role_title = models.CharField(max_length=160, blank=True)
    seniority = models.CharField(max_length=60, blank=True)
    seniority_evidence = models.TextField(blank=True)
    seniority_inferred = models.BooleanField(default=False)
    context = models.TextField(blank=True)
    responsibilities = models.JSONField(default=list)  # [{"text", "evidence"}]
    ambiguities = models.JSONField(default=list)  # [str]
    extraction_model = models.CharField(max_length=100, blank=True)
    extraction_prompt = models.CharField(max_length=20, blank=True)
    extracted_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    match_summary = models.TextField(blank=True)
    matched_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.label


class JobRequirement(models.Model):
    class Kind(models.TextChoices):
        REQUIRED = "required", "Required skill"
        DESIRED = "desired", "Desirable skill"
        BEHAVIORAL = "behavioral", "Behavioural competency"
        EXPERIENCE = "experience", "Experience requirement"

    class Basis(models.TextChoices):
        EXPLICIT = "explicit", "Stated in the description"
        INFERRED = "inferred", "Inferred"
        LEARNER = "learner", "Added by you"

    class Match(models.TextChoices):
        DEMONSTRATED = "demonstrated", "Demonstrated"
        DECLARED = "declared", "Declared"
        TRANSFERABLE = "transferable", "Transferable"
        PARTIAL = "partial_gap", "Partial gap"
        MISSING = "missing", "Missing"
        UNKNOWN = "unknown", "Unknown"

    job = models.ForeignKey(JobOpportunity, on_delete=models.CASCADE, related_name="requirements")
    order = models.PositiveSmallIntegerField(default=0)
    kind = models.CharField(max_length=12, choices=Kind)
    text = models.CharField(max_length=300)
    basis = models.CharField(max_length=10, choices=Basis)
    evidence = models.TextField(blank=True, help_text="Exact quote from the description; empty when inferred.")
    note = models.TextField(blank=True, help_text="Why it was inferred, or what is ambiguous.")
    skill = models.ForeignKey(Skill, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Competencies of the linked goal that train this requirement (set by the match, checked by code).
    related_skills = models.ManyToManyField(Skill, blank=True, related_name="+")
    included = models.BooleanField(default=True)
    edited_by_learner = models.BooleanField(default=False)
    match = models.CharField(max_length=14, choices=Match, blank=True)
    match_basis = models.TextField(blank=True)
    transfer_from = models.CharField(max_length=200, blank=True)
    to_confirm = models.TextField(blank=True)
    # Asks for professional or production experience: study prepares for it but never satisfies it.
    professional = models.BooleanField(default=False)
    profile_evidence = models.TextField(blank=True, help_text="Exact profile text a declared or missing status rests on.")
    decided_by_code = models.TextField(blank=True, help_text="A deterministic comparison that set the status, if any.")

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return self.text

    @property
    def is_skill(self) -> bool:
        return self.kind in (self.Kind.REQUIRED, self.Kind.DESIRED)


class InterviewSession(models.Model):
    class Objective(models.TextChoices):
        JOB = "job", "Prepare for the job opportunity"
        STACK = "stack", "Check knowledge of the stack"
        COMPETENCY = "competency", "Assess one competency"
        SENIORITY = "seniority", "Prepare for a seniority level"
        DIAGNOSTIC = "diagnostic", "Diagnose prior knowledge before planning"

    class Purpose(models.TextChoices):
        INTERVIEW = "interview", "Technical interview"
        DIAGNOSTIC = "diagnostic", "Diagnostic before planning"

    class Type(models.TextChoices):
        FUNDAMENTALS = "fundamentals", "Technical fundamentals"
        SYSTEM_DESIGN = "system_design", "System design"
        CODE_REASONING = "code_reasoning", "Code reasoning"
        DEBUGGING = "debugging", "Debugging scenarios"
        MIXED = "mixed", "Mixed interview"

    class Depth(models.TextChoices):
        STANDARD = "standard", "Standard"
        DEEP = "deep", "Deep — push on limits and edge cases"

    class Status(models.TextChoices):
        PLANNED = "planned", "Topics proposed, not started"
        ACTIVE = "active", "In progress"
        ENDED = "ended", "Ended, not assessed"
        ASSESSED = "assessed", "Assessed"

    goal = models.ForeignKey(LearningGoal, on_delete=models.CASCADE, related_name="tech_interviews")
    # Same conductor loop for both: a professional interview, or a diagnostic of prior knowledge before planning.
    purpose = models.CharField(max_length=10, choices=Purpose, default=Purpose.INTERVIEW)
    # Diagnostic only: [{competency, skill_ref, uncertainty, plan_impact, known_basis}] chosen by the AI.
    plan = models.JSONField(default=list, blank=True)
    plan_reason = models.TextField(blank=True)
    objective = models.CharField(max_length=12, choices=Objective)
    interview_type = models.CharField(max_length=16, choices=Type, default=Type.MIXED)
    depth = models.CharField(max_length=10, choices=Depth, default=Depth.STANDARD)
    target_seniority = models.CharField(max_length=40, blank=True)
    duration_minutes = models.PositiveSmallIntegerField(default=20)
    skills = models.ManyToManyField(Skill, related_name="+")
    status = models.CharField(max_length=10, choices=Status, default=Status.ACTIVE)
    ended_early = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def max_questions(self) -> int:
        """Questions including follow-ups: about one every three minutes, between 3 and 12."""
        return max(3, min(12, self.duration_minutes // 3))

    @property
    def current_turn(self):
        return self.turns.filter(answered_at__isnull=True).first() if self.status == self.Status.ACTIVE else None


class InterviewTurn(models.Model):
    class Kind(models.TextChoices):
        QUESTION = "question", "Question"
        FOLLOW_UP = "follow_up", "Follow-up"

    session = models.ForeignKey(InterviewSession, on_delete=models.CASCADE, related_name="turns")
    order = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=10, choices=Kind)
    competency = models.CharField(max_length=120)
    question = models.TextField()
    # Why the interviewer asked this (which limit of the earlier answer it tests). Shown only after the interview.
    probe = models.TextField(blank=True)
    answer = models.TextField(blank=True)
    skipped = models.BooleanField(default=False)
    answered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order"]


class InterviewAssessment(models.Model):
    session = models.OneToOneField(InterviewSession, on_delete=models.CASCADE, related_name="assessment")
    summary = models.TextField()
    # [{competency, coverage, level, strengths, gaps}] — level is a rubric band, never a hiring prediction.
    competencies = models.JSONField(default=list)
    # [{competency, dimension, kind: strength|gap|hypothesis, observation, evidence, turn, evidence_found}]
    findings = models.JSONField(default=list)
    # [{kind, competency, reason, step_key, adaptation_id}]
    recommendations = models.JSONField(default=list)
    limitations = models.TextField(blank=True)
    # Diagnostic only: the learner confirms or corrects the result before it reaches planning.
    learner_edits = models.JSONField(default=dict, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    model = models.CharField(max_length=100, blank=True)
    prompt_version = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
