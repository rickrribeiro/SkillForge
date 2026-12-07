from pydantic import BaseModel, Field


class LessonDraft(BaseModel):
    central_question: str = Field(description="The one well-bounded question this lesson answers.")
    content_markdown: str = Field(description="The full masterclass in Markdown.")
