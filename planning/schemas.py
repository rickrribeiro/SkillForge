"""Pydantic contracts for the planning agents. The AI fills these; code validates."""

from typing import Literal

from pydantic import BaseModel, Field


class ProposedSkill(BaseModel):
    ref: str = Field(description='Official skill id as a string (e.g. "52"), or "new:<short-name>" for knowledge the graph lacks.')
    name: str
    category_ref: str | None = Field(description="For new skills: the official skill id this belongs under. Null otherwise.")
    status: Literal["known", "transferable", "gap"]
    importance: Literal["core", "supporting"]
    rationale: str = Field(description="Why the goal needs this, in one or two sentences.")
    transfers_from: list[str] = Field(description="Refs of the learner's declared skills that partly carry over.")
    transfer_note: str = Field(description="What carries over and what does not. Empty if nothing transfers.")
    prerequisites: list[str] = Field(description="Refs of other skills in this list that must be learned first.")


class GapProposal(BaseModel):
    goal_interpretation: str
    summary: str
    skills: list[ProposedSkill]


class ProposedStep(BaseModel):
    key: str = Field(description="Stable kebab-case id. Reuse the key of a current step when it keeps the same meaning.")
    title: str
    kind: Literal["foundation", "workshop", "project", "review"]
    objective: str = Field(description="The one central question or capability this step delivers.")
    skills: list[str] = Field(description="Refs of required skills this step teaches.")
    rationale: str = Field(description="Why this learner needs this step, referring to their background.")
    prerequisites: list[str] = Field(description="Keys of earlier steps that must be done first.")
    effort_hours: float
    outcome: str = Field(description="What the learner can do afterwards.")
    practice: str = Field(description="A concrete practical activity.")
    completion_criteria: list[str] = Field(description="2-4 verifiable criteria.")
    same_meaning_as_current: bool = Field(description="True only when the key is reused and the objective and criteria are equivalent.")


class ProposedModule(BaseModel):
    title: str
    objective: str
    steps: list[ProposedStep]


class PathProposalSchema(BaseModel):
    title: str
    overview: str
    modules: list[ProposedModule]


# Hierarchical planning composes into the same shape; the direct planner's contract is unchanged.
class ComposedStep(ProposedStep):
    kind: Literal["foundation", "workshop", "project", "assessment", "review"]
    central_question: str = ""
    autonomy: str = ""
    deliverables: list[str] = []
    phase: str = ""


class ComposedModule(ProposedModule):
    steps: list[ComposedStep]


class ComposedPath(PathProposalSchema):
    modules: list[ComposedModule]
