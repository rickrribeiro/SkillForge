from profiles.goals import active_goal
from profiles.models import LearningGoal


def goal_nav(request):
    """The goal the sidebar points at: the one in the URL, else the active one."""
    if not request.user.is_authenticated:
        return {}
    current = getattr(request, "goal", None) or active_goal(request.user)
    goals = LearningGoal.objects.filter(profile__user=request.user).exclude(status=LearningGoal.Status.ARCHIVED)
    return {"nav_goal": current, "nav_goals": goals}
