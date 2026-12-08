"""Read-only summary of one learning goal: where it stands and the single next action."""

from dataclasses import dataclass

from django.urls import reverse

from planning import gaps, paths
from planning.models import GapAnalysis, LearningPath, PathProposal, Step
from profiles.models import LearningGoal


@dataclass
class GoalSummary:
    goal: LearningGoal
    analysis: GapAnalysis | None
    path: LearningPath | None
    proposal: PathProposal | None
    next_step: Step | None
    done: int
    total: int
    action: dict

    @property
    def percent_done(self) -> int:
        return round(100 * self.done / self.total) if self.total else 0


def summarize(goal: LearningGoal) -> GoalSummary:
    analysis = gaps.current_analysis(goal)
    path = paths.active_path(goal)
    proposal = goal.proposals.filter(applied_at__isnull=True, discarded_at__isnull=True).first()
    steps = list(path.steps.all()) if path else []
    step = paths.next_step(path) if path else None
    return GoalSummary(
        goal=goal,
        analysis=analysis,
        path=path,
        proposal=proposal,
        next_step=step,
        done=sum(1 for s in steps if s.is_done),
        total=len(steps),
        action=next_action(goal, analysis, path, proposal, step),
    )


def next_action(goal, analysis, path, proposal, step) -> dict:
    """The single most useful thing to do now for this goal."""
    if not goal.profile.skills.exists():
        return {"label": "Describe your current skills", "url": reverse("profile"),
                "why": "Every goal is personalized from your developer profile."}
    if not goal.has_goal:
        return {"label": "Describe this goal", "url": reverse("goal_overview", args=[goal.pk]),
                "why": "Say what you want to be able to do."}
    if not analysis:
        return {"label": "Run the gap analysis", "url": reverse("gap_analysis", args=[goal.pk]),
                "why": "Find out what this goal needs that you do not have yet."}
    if proposal:
        return {"label": "Review the plan proposal", "url": reverse("path_proposal", args=[proposal.pk]),
                "why": "A new plan is waiting. Nothing changes until you apply it."}
    if not path:
        return {"label": "Build the learning path", "url": reverse("learning_path", args=[goal.pk]),
                "why": "Turn the gaps into an ordered plan with estimates."}
    if step:
        return {"label": step.title, "url": reverse("study", args=[step.pk]),
                "why": step.objective, "step": step}
    return {"label": "Review your learning state", "url": reverse("learning_state", args=[goal.pk]),
            "why": "All steps are done. Completion is not mastery: keep practising."}


# --- evidence on the plan (read-only; nothing here assesses or promotes anything) -----------


def pending_suggestions(path: LearningPath | None):
    """Evidence-based suggestions still waiting for the learner's decision, newest first."""
    from learning.models import Adaptation

    if not path:
        return []
    return list(Adaptation.objects.filter(step__path=path, status=Adaptation.Status.PROPOSED)
                .select_related("step", "attempt__exercise", "interview").order_by("-created_at"))


def annotate_evidence(path: LearningPath, steps: list[Step]) -> None:
    """Attach to each step what the plan's explanation needs, from data that already exists:

    - ``skill_tags``: (name, status) with the status the gap analysis gave each skill (gap, transferable, known);
    - ``attempts``: assessed exercise answers on this step or its equivalent earlier versions;
    - ``waiting``: the evidence-based suggestion awaiting a decision, if any.
    """
    from learning.models import Attempt

    status = {r.skill_id: r.status for r in path.analysis.required.all()} if path.analysis_id else {}
    waiting = {}
    for a in pending_suggestions(path):
        waiting.setdefault(a.step_id, a)
    lineage = {s.pk: [x.pk for x in s.lineage()] for s in steps}
    all_ids = {pk for chain in lineage.values() for pk in chain}
    attempts: dict[int, list] = {}
    for att in Attempt.objects.filter(exercise__step_id__in=all_ids).select_related("exercise").order_by("-created_at"):
        attempts.setdefault(att.exercise.step_id, []).append(att)
    for s in steps:
        s.skill_tags = [(k.name, status.get(k.pk, "")) for k in s.skills.all()]
        s.attempts = [a for pk in lineage[s.pk] for a in attempts.get(pk, [])][:3]
        s.waiting = waiting.get(s.pk)
