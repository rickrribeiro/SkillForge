from typing import Literal

from pydantic import BaseModel, Field


class InterviewStep(BaseModel):
    done: bool = Field(description="True when you know enough to plan well, or when told to finish.")
    question: str = Field(description="The next single question. Empty when done.")
    why: str = Field(description="One sentence telling the learner how the answer changes their plan. Empty when done.")
    suggested_answers: list[str] = Field(description="0-4 short typical answers the learner can pick. Empty when done or open-ended.")
    briefing: str = Field(description="When done: the planning briefing in Markdown. Otherwise empty.")
    granularity: Literal["focused", "balanced", "extensive"]
    open_assumptions: list[str] = Field(description="Assumptions you would make if the learner stopped now.")
