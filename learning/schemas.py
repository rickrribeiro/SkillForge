from pydantic import BaseModel, Field


class LessonDraft(BaseModel):
    central_question: str = Field(description="The one well-bounded question this lesson answers.")
    content_markdown: str = Field(description="The full masterclass in Markdown.")


class ExplanationDraft(BaseModel):
    title: str = Field(description="Short title naming the difficulty addressed.")
    content_markdown: str = Field(description="The complementary explanation in Markdown.")


from typing import Literal  # noqa: E402


class ExerciseDraft(BaseModel):
    kind: Literal["conceptual", "scenario", "code_reading", "implementation", "debugging", "decision"]
    title: str
    prompt_markdown: str = Field(description="The task as the learner sees it. Self-contained; include any code to read.")
    criteria: list[str] = Field(description="2-4 observable things a good answer must show.")
    hint: str = Field(description="A nudge toward the reasoning, never the answer.")
    reference_answer: str = Field(description="A model answer in Markdown, for assessment and for the learner after revealing.")


class ExerciseSet(BaseModel):
    exercises: list[ExerciseDraft]


class CriterionResult(BaseModel):
    criterion: str
    result: Literal["met", "partial", "not_met"]
    evidence: str = Field(description="Quote or paraphrase the part of the answer that shows it, or what is missing.")


class RemedialStep(BaseModel):
    title: str
    objective: str
    practice: str
    completion_criteria: list[str]
    effort_hours: float


class AssessmentDraft(BaseModel):
    verdict: Literal["correct", "partial", "gap", "insufficient"]
    criteria_results: list[CriterionResult]
    feedback: str = Field(description="Formative feedback in Markdown, addressed to the learner.")
    misconception: str = Field(description="The specific wrong idea the answer reveals, or empty.")
    difficulty: str = Field(description="Short name of the concept the learner struggles with, or empty when correct.")
    recommended_action: Literal[
        "none", "review", "alternative_explanation", "extra_exercise", "prerequisite", "remedial_step"
    ]
    action_rationale: str = Field(description="Why this action fits the evidence. Empty when none.")
    remedial_step: RemedialStep | None = Field(description="Only when recommended_action is remedial_step.")


class TutorReply(BaseModel):
    answer_markdown: str = Field(description="The tutor's reply in Markdown.")
    suggestion: Literal["none", "practice", "explanation", "earlier_step", "later_step"] = Field(
        description="What would help next, if anything."
    )


class CardDraft(BaseModel):
    front: str = Field(description="A question that requires recalling or reasoning about one idea.")
    back: str = Field(description="The answer, at most about 60 words.")


class CardSet(BaseModel):
    cards: list[CardDraft]
