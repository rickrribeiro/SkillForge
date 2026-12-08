"""Hierarchical planning: a curriculum map approved by the learner, phases expanded one at a time,
and an independent review. Composition turns them into an ordinary PathProposal, so the plan the
learner applies is the same LearningPath every other feature already uses."""

import hashlib
import json

from django.db import models

from planning.models import GapAnalysis, PathProposal
from profiles.models import LearningGoal


def digest(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class CurriculumMap(models.Model):
    class Status(models.TextChoices):
        PROPOSED = "proposed", "Proposed"
        APPROVED = "approved", "Approved"
        SUPERSEDED = "superseded", "Replaced by a newer version"

    goal = models.ForeignKey(LearningGoal, on_delete=models.CASCADE, related_name="curriculum_maps")
    analysis = models.ForeignKey(GapAnalysis, on_delete=models.CASCADE, related_name="+")
    version = models.PositiveIntegerField()
    based_on = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    adjustment = models.TextField(blank=True, help_text="The learner's request that produced this version.")
    status = models.CharField(max_length=10, choices=Status, default=Status.PROPOSED)
    content = models.JSONField()  # CurriculumMapDraft
    model = models.CharField(max_length=100, blank=True)
    prompt_version = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-version"]
        constraints = [models.UniqueConstraint(fields=["goal", "version"], name="unique_map_version")]

    def content_json(self) -> str:
        return json.dumps(self.content, ensure_ascii=False, separators=(",", ":"))

    def phase(self, phase_id: str) -> dict:
        return next(p for p in self.content["phases"] if p["id"] == phase_id)

    def phase_contract(self, phase_id: str) -> dict:
        """Everything a phase depends on. Its hash decides whether an expansion is still valid."""
        c = self.content
        p = self.phase(phase_id)
        k_ids = set(p["teaches"]) | set(p["receives"])
        return {
            "objective": c["objective"], "scenario": c["scenario"], "phase": p,
            "knowledge": [k for k in c["knowledge"] if k["id"] in k_ids],
            "competencies": [x for x in c["competencies"] if x["id"] in p["competencies"]],
            "milestones": [m for m in c["milestones"] if m["id"] in p["milestones"]],
        }

    def contract_hash(self, phase_id: str) -> str:
        return digest(self.phase_contract(phase_id))


class PhaseExpansion(models.Model):
    class Status(models.TextChoices):
        DONE = "done", "Generated"
        FAILED = "failed", "Failed"
        SUPERSEDED = "superseded", "Replaced"

    map = models.ForeignKey(CurriculumMap, on_delete=models.CASCADE, related_name="expansions")
    phase_id = models.CharField(max_length=10)
    contract_hash = models.CharField(max_length=64)
    status = models.CharField(max_length=10, choices=Status)
    content = models.JSONField(null=True, blank=True)  # PhaseExpansionDraft
    error = models.TextField(blank=True)
    request = models.TextField(blank=True, help_text="Learner's revision request for this phase, if any.")
    reused_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    model = models.CharField(max_length=100, blank=True)
    prompt_version = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class CurriculumReview(models.Model):
    map = models.ForeignKey(CurriculumMap, on_delete=models.CASCADE, related_name="reviews")
    input_hash = models.CharField(max_length=64)
    summary = models.TextField()
    # [{severity, category, refs, evidence, evidence_found, consequence, proposal, decision}]
    findings = models.JSONField(default=list)
    model = models.CharField(max_length=100, blank=True)
    prompt_version = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


def composed_proposals(goal):
    return PathProposal.objects.filter(goal=goal, curriculum_map__isnull=False)
