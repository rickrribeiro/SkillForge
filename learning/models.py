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
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version"]

    def __str__(self):
        return f"Lesson v{self.version}: {self.central_question}"
