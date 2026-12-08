"""Pydantic contracts for curriculum intelligence. The AI fills these; code validates and composes."""

from typing import Literal

from pydantic import BaseModel, Field

from career.schemas import InterviewFinding

# --- diagnostic before planning ----------------------------------------------------------


class DiagnosticTopic(BaseModel):
    competency: str = Field(description="Short name of the knowledge to probe, e.g. 'PostgreSQL isolation and locking'.")
    skill_ref: str = Field(description='Official skill id, a ref from the gap analysis, or "new:<Name>".')
    uncertainty: str = Field(description="What is unknown and why: what the profile says versus what the goal needs.")
    plan_impact: str = Field(description="How the answer would change the plan (where it starts, what it skips or adds).")
    known_basis: str = Field(description="What the profile, adjacent skills or evidence say about it today.")


class DiagnosticPlan(BaseModel):
    useful: bool = Field(description="False when no uncertainty would change the plan; then topics is empty.")
    reason: str = Field(description="Why a diagnostic is or is not worth the learner's time, in one or two sentences.")
    topics: list[DiagnosticTopic]


class TopicResult(BaseModel):
    competency: str
    coverage: Literal["investigated", "partly_investigated", "not_investigated"]
    declared: str = Field(description="What the learner declared about it, or 'nothing declared'.")
    observed: str = Field(description="Reasoning observed in the answers, or empty when none.")
    gaps: str = Field(description="Gaps the answers showed, or empty.")
    remaining_uncertainty: str = Field(description="What is still unknown after the answers.")
    recommendation: Literal["teach_from_fundamentals", "refresh_then_build", "build_on_it", "keep_conservative"]
    rationale: str = Field(description="Why this recommendation, tied to the answers.")


class DiagnosticResultDraft(BaseModel):
    summary: str
    topics: list[TopicResult]
    findings: list[InterviewFinding]
    limitations: str


# --- hierarchical planning: the curriculum map --------------------------------------------


class MapObjective(BaseModel):
    goal: str = Field(description="The main objective, as one capability statement.")
    context: str
    scope: str = Field(description="What is in and out of scope.")
    depth: str = Field(description="How deep the learner must go, e.g. 'operate in production', 'read and modify'.")
    prior_knowledge: str = Field(description="Relevant prior knowledge and how the curriculum uses it.")
    constraints: str = Field(description="Real constraints (deadline, tools), or 'none stated'.")
    outcomes: list[str] = Field(description="Expected final outcomes, verifiable.")
    requires_autonomy: bool = Field(description="True when the goal needs professional autonomy (work unaided).")


class KnowledgeItem(BaseModel):
    id: str = Field(description="K1, K2, … unique in the map.")
    name: str
    description: str
    skill_ref: str = Field(description="Ref of a required skill from the gap analysis this belongs to.")
    priority: Literal["essential", "recommended", "optional"]
    treatment: Literal["teach", "apply", "present"] = Field(
        description="teach: in depth with mechanisms; apply: use what was taught; present: awareness only."
    )
    depends_on: list[str] = Field(description="K ids that must be learned first.")
    competencies: list[str] = Field(description="C ids this knowledge serves.")


class Competency(BaseModel):
    id: str = Field(description="C1, C2, …")
    can_do: str = Field(description="What the learner must be able to do.")
    knowledge: list[str] = Field(description="K ids needed.")
    criteria: list[str] = Field(description="Verifiable criteria.")
    evidence: str = Field(description="Evidence expected (an exercise, a deliverable, a defence).")


class Milestone(BaseModel):
    id: str = Field(description="M1, M2, …")
    title: str
    kind: Literal["intermediate", "final"]
    phase: str = Field(description="The P id where it is reached.")
    demonstrates: list[str] = Field(description="C ids it demonstrates.")


class Phase(BaseModel):
    id: str = Field(description="P1, P2, … in order.")
    title: str
    objective: str = Field(description="The central objective of the phase.")
    teaches: list[str] = Field(description="K ids this phase develops (teach or apply).")
    receives: list[str] = Field(description="K ids taught by earlier phases that this phase builds on.")
    depends_on: list[str] = Field(description="Earlier P ids.")
    competencies: list[str] = Field(description="C ids developed.")
    out_of_scope: str = Field(description="What this phase deliberately leaves to others.")
    milestones: list[str] = Field(description="M ids reached in this phase.")
    deliverables: list[str]
    scenario_increment: str = Field(description="How the cumulative project grows in this phase, or empty.")


class CurriculumMapDraft(BaseModel):
    title: str
    objective: MapObjective
    scenario: str = Field(description="The cumulative project the phases evolve, or empty when none fits.")
    knowledge: list[KnowledgeItem]
    competencies: list[Competency]
    phases: list[Phase]
    milestones: list[Milestone]


# --- hierarchical planning: one phase in detail -------------------------------------------


class PhaseStep(BaseModel):
    key: str = Field(description="Kebab-case, unique in the whole curriculum; start it with the phase id, e.g. 'p2-…'.")
    title: str
    kind: Literal["foundation", "workshop", "project", "assessment", "review"]
    central_question: str = Field(description="The one bounded question the step answers.")
    objective: str
    concepts: list[str] = Field(description="Concepts and mechanisms taught (foundation) or used (others).")
    scope: str = Field(description="What the step covers and leaves out.")
    knowledge: list[str] = Field(description="K ids of this phase or received ones that the step works on.")
    prerequisites: list[str] = Field(description="Keys of earlier steps in this phase.")
    autonomy: Literal["guided", "assisted", "independent", "defense", ""] = Field(
        description="For workshop and project: how much help the learner gets. Empty for other kinds."
    )
    activities: str = Field(description="What the learner does.")
    deliverables: list[str] = Field(description="For workshop and project: what is handed in. Empty otherwise.")
    completion_criteria: list[str] = Field(description="Verifiable criteria.")
    effort_hours: float
    rationale: str = Field(description="Why this learner needs it here.")


class PhaseExpansionDraft(BaseModel):
    summary: str = Field(description="One paragraph: what the phase delivers and how its steps progress.")
    steps: list[PhaseStep]


# --- independent curriculum review -----------------------------------------------------


class CurriculumFinding(BaseModel):
    severity: Literal["blocking", "important", "improvement"]
    category: Literal[
        "essential_gap", "compression", "granularity", "progression", "workshop_prerequisite",
        "unassessed_competency", "goal_not_reached", "milestone_replaces_goal", "missing_dependency",
    ]
    refs: list[str] = Field(description="Exact ids involved: K…, C…, P…, M… or step keys.")
    evidence: str = Field(description="Exact text from the curriculum, or 'absent: <what is missing and where>'.")
    consequence: str = Field(description="What the learner would fail to learn or do.")
    proposal: str = Field(description="A concrete, local correction.")


class CurriculumReviewDraft(BaseModel):
    summary: str
    findings: list[CurriculumFinding]
