from typing import Literal

from pydantic import BaseModel, Field


class ExtractedItem(BaseModel):
    text: str = Field(description="The requirement in a few words, faithful to the description.")
    evidence: str = Field(description="Exact quote from the description that states it; empty only when inferred.")
    inferred: bool = Field(description="True when the description does not state it explicitly.")
    note: str = Field(description="For inferred items: what the inference rests on. Otherwise empty, or an ambiguity.")


class ExtractedRequirement(ExtractedItem):
    kind: Literal["required", "desired", "behavioral", "experience"]
    skill_ref: str = Field(
        description="Official skill ref from the graph, new:<Name> for knowledge the graph lacks, or empty "
        "for behavioural or experience requirements that are not a skill."
    )


class JobExtraction(BaseModel):
    role_title: str
    seniority: str = Field(description="Expected seniority as the description puts it, or 'not stated'.")
    seniority_evidence: str = Field(description="Exact quote, or empty when inferred or not stated.")
    seniority_inferred: bool
    context: str = Field(description="Professional context: product, team, domain, as stated. One or two sentences.")
    responsibilities: list[ExtractedItem]
    requirements: list[ExtractedRequirement]
    ambiguities: list[str] = Field(description="What the description leaves unclear or contradictory.")


class RequirementMatch(BaseModel):
    id: int = Field(description="The requirement id given in the input.")
    status: Literal["declared", "transferable", "partial_gap", "missing", "unknown"]
    basis: str = Field(description="What in the profile this rests on, in one sentence.")
    transfer_from: list[str] = Field(description="Declared skill refs that carry over; only for transferable or partial_gap.")
    to_confirm: str = Field(description="What the learner should confirm or clarify, or empty.")
    professional: bool = Field(
        description="True when the requirement asks for professional or production experience (years, shipped or operated systems), "
        "which study and exercises cannot satisfy."
    )
    experience_ref: str = Field(
        description='For a requirement asking for N years: the declared skill ref whose years it counts, "total" for overall '
        "professional years, or empty when the profile gives no comparable figure."
    )
    profile_evidence: str = Field(
        description="For 'missing': the exact profile text stating the learner lacks it. Otherwise the exact profile text "
        "the status rests on, or empty."
    )
    covered_by: list[str] = Field(
        description="Refs of the linked goal's skills that train this requirement; empty when no goal is linked."
    )


class JobMatch(BaseModel):
    summary: str = Field(description="Two or three sentences: strongest fit, most relevant gaps. No hiring prediction.")
    requirements: list[RequirementMatch]
    preparation: list[str] = Field(description="2-5 concrete preparation recommendations, most important first.")


class InterviewerMove(BaseModel):
    action: Literal["ask", "follow_up", "finish"]
    competency: str = Field(description="Name of the competency this question tests, from the selected list.")
    question: str = Field(description="The question as the candidate sees it. Never contains the answer.")
    probe: str = Field(description="Private: which part or limit of the earlier answer this tests, or why this topic now.")


class CompetencyResult(BaseModel):
    competency: str
    coverage: Literal["assessed", "partly_assessed", "not_assessed"]
    level: Literal["insufficient", "developing", "solid", "not_rated"] = Field(
        description="Rubric band for what the answers showed; not_rated when coverage is not_assessed."
    )
    strengths: str
    gaps: str


class InterviewFinding(BaseModel):
    competency: str
    dimension: Literal[
        "accuracy", "depth", "mechanism", "reasoning", "trade_offs", "context", "limitations"
    ]
    kind: Literal["strength", "gap", "hypothesis"] = Field(
        description="hypothesis: plausible from the answers but not shown by them."
    )
    observation: str
    evidence: str = Field(description="Exact quote from the candidate's answers that supports this.")
    turn: int = Field(description="Number of the turn the quote comes from.")


class InterviewRecommendation(BaseModel):
    kind: Literal["review", "extra_exercise", "alternative_explanation", "remedial_step", "prerequisite", "reassess"]
    competency: str
    reason: str = Field(description="Which finding this follows from, and what it should change.")
    step_key: str = Field(description="Key of the plan step it applies to, from the list given, or empty.")


class InterviewAssessmentDraft(BaseModel):
    summary: str
    competencies: list[CompetencyResult]
    findings: list[InterviewFinding]
    recommendations: list[InterviewRecommendation]
    limitations: str = Field(description="What this interview could not show (it is text, not implementation).")
