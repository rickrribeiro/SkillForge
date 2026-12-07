from profiles.goals import active_goal
from profiles.models import LearningGoal


def goal_nav(request):
    """The goal the sidebar points at: the one in the URL, else the active one."""
    if not request.user.is_authenticated:
        return {}
    current = getattr(request, "goal", None) or active_goal(request.user)
    goals = LearningGoal.objects.filter(profile__user=request.user).exclude(status=LearningGoal.Status.ARCHIVED)
    nav_step = None
    if current:
        from planning.paths import active_path, next_step

        path = active_path(current)
        nav_step = (next_step(path) or path.steps.first()) if path else None
    due = 0
    if current:
        from learning.cards import due_cards

        due = due_cards(current).count()
    return {"nav_goal": current, "nav_goals": goals, "nav_step": nav_step, "nav_due_cards": due}
