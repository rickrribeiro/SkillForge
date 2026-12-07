"""Learning goals: one independent journey each, sharing the developer profile.

Every goal-scoped page names its goal in the URL (``/goals/<goal_id>/...``) and
goes through ``goal_view``, which checks ownership. Objects reached by their own
id (steps, exercises, proposals) are checked through their goal's owner.
"""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404

from profiles.models import LearnerProfile, LearningGoal
from profiles.services import get_or_create_profile

Status = LearningGoal.Status

# Manual status changes offered in My Learning: action -> (allowed from, new status).
TRANSITIONS = {
    "pause": ({Status.PLANNING, Status.IN_PROGRESS}, Status.PAUSED),
    "resume": ({Status.PAUSED}, None),  # back to planning or in progress, from the data
    "complete": ({Status.IN_PROGRESS, Status.PAUSED}, Status.COMPLETED),
    "reopen": ({Status.COMPLETED}, None),
    "archive": (set(Status.values) - {Status.ARCHIVED}, Status.ARCHIVED),
    "restore": ({Status.ARCHIVED}, None),
}


def own_goal(user, goal_id) -> LearningGoal:
    return get_object_or_404(LearningGoal.objects.select_related("profile"), pk=goal_id, profile__user=user)


def remember(goal: LearningGoal) -> None:
    """Make ``goal`` the one the workspace opens by default."""
    if goal.profile.active_goal_id != goal.pk and not goal.is_archived:
        LearnerProfile.objects.filter(pk=goal.profile_id).update(active_goal=goal)
        goal.profile.active_goal = goal


def goal_view(view):
    """Resolve ``goal_id`` from the URL, enforce ownership and pass the goal to the view."""

    @login_required
    @wraps(view)
    def wrapper(request, goal_id, *args, **kwargs):
        goal = own_goal(request.user, goal_id)
        request.goal = goal
        remember(goal)
        return view(request, goal, *args, **kwargs)

    return wrapper


def active_goal(user) -> LearningGoal | None:
    profile = LearnerProfile.objects.filter(user=user).select_related("active_goal").first()
    if not profile:
        return None
    if profile.active_goal and not profile.active_goal.is_archived:
        return profile.active_goal
    return profile.goals.exclude(status=Status.ARCHIVED).first()


def create_goal(user, **fields) -> LearningGoal:
    profile = get_or_create_profile(user)
    targets = fields.pop("target_skills", [])
    goal = LearningGoal.objects.create(profile=profile, **fields)
    goal.target_skills.set(targets)
    remember(goal)
    return goal


def change_status(goal: LearningGoal, action: str) -> bool:
    allowed, new = TRANSITIONS.get(action, (set(), None))
    if goal.status not in allowed:
        return False
    if new is None:
        new = Status.IN_PROGRESS if goal.paths.filter(is_active=True).exists() else Status.PLANNING
    goal.status = new
    goal.save(update_fields=["status", "updated_at"])
    if new == Status.ARCHIVED and goal.profile.active_goal_id == goal.pk:
        LearnerProfile.objects.filter(pk=goal.profile_id).update(active_goal=None)
    return True
