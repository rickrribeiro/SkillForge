"""Create the synthetic demo learner (no AI content is pre-generated)."""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from catalog.models import Skill
from profiles.models import DeclaredSkill, LearnerProfile, LearningGoal

DEMO_USERNAME = "demo"
DEMO_PASSWORD = "skillforge-demo"

DECLARED = [  # (official id, level, years)
    (26, 4, 7),   # TypeScript
    (33, 4, 8),   # Node.js
    (377, 4, 8),  # REST API
    (14, 3, 6),   # PostgreSQL
    (92, 3, 8),   # SQL
    (13, 3, 5),   # Docker
    (17, 3, 4),   # AWS
    (71, 3, 4),   # Microservices
    (233, 4, 9),  # Git
]


class Command(BaseCommand):
    help = "Create (or reset) the synthetic demo learner: a senior Node.js engineer moving to Go."

    @transaction.atomic
    def handle(self, *args, **options):
        User = get_user_model()
        User.objects.filter(username=DEMO_USERNAME).delete()
        user = User.objects.create_user(DEMO_USERNAME, password=DEMO_PASSWORD)
        profile = LearnerProfile.objects.create(
            user=user,
            current_role="Senior backend engineer (TypeScript / Node.js)",
            years_experience=9,
            experience_summary=(
                "Synthetic demo persona. Builds REST APIs and event-driven services in "
                "Node.js/TypeScript (Express, NestJS), PostgreSQL, Docker and AWS (ECS, Lambda, SQS). "
                "Has designed a microservice split and owns system design reviews. "
                "No production experience with Go."
            ),
            preferences="Learn by building; compare with Node.js where it helps. Short theory, real code.",
        )
        goal = LearningGoal.objects.create(
            profile=profile,
            name="Go backend engineer",
            goal_type=LearningGoal.GoalType.NEW_STACK,
            goal=(
                "Become a productive backend engineer in Go: write idiomatic, concurrent HTTP "
                "services with PostgreSQL that a Go team would accept in code review."
            ),
            weekly_hours=6,
            constraints="About 6 hours per week, mostly weekends.",
        )
        goal.target_skills.set([Skill.objects.get(official_id=52)])
        profile.active_goal = goal
        profile.save(update_fields=["active_goal"])
        for official_id, level, years in DECLARED:
            DeclaredSkill.objects.create(
                profile=profile,
                skill=Skill.objects.get(official_id=official_id),
                level=level,
                years=years,
            )
        self.stdout.write(self.style.SUCCESS(
            f"Demo learner ready: {DEMO_USERNAME} / {DEMO_PASSWORD} (synthetic data)."
        ))
