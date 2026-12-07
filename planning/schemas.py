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
