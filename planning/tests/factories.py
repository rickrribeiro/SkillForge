"""Synthetic learner used across planning tests (the Go demo scenario)."""

from django.contrib.auth import get_user_model

from catalog.models import Skill
from profiles.models import DeclaredSkill, LearnerProfile, LearningGoal


def go_learner(username="ana") -> LearningGoal:
    """A developer profile with one Go learning goal; returns the goal."""
    user = get_user_model().objects.create_user(username, password="pw-12345-x")
    profile = LearnerProfile.objects.create(user=user, current_role="Senior backend engineer", years_experience=8)
    for official_id, level in [(33, 4), (26, 4), (14, 3), (13, 3), (377, 4), (17, 2)]:
        DeclaredSkill.objects.create(
            profile=profile, skill=Skill.objects.get(official_id=official_id), level=level
        )
    return add_goal(profile)


def add_goal(profile, name="Go", goal="Work as a backend engineer writing Go services", target=52) -> LearningGoal:
    learning_goal = LearningGoal.objects.create(profile=profile, name=name, goal=goal, weekly_hours=6)
    learning_goal.target_skills.set([Skill.objects.get(official_id=target)])
    profile.active_goal = learning_goal
    profile.save(update_fields=["active_goal"])
    return learning_goal


def gap_proposal(**overrides) -> dict:
    proposal = {
        "goal_interpretation": "Ship production Go HTTP services.",
        "summary": "REST and SQL carry over; Go's concurrency and error model do not.",
        "skills": [
            {"ref": "52", "name": "Golang", "category_ref": None, "status": "gap", "importance": "core",
             "rationale": "The goal language.", "transfers_from": [], "transfer_note": "", "prerequisites": []},
            {"ref": "new:go-concurrency", "name": "Go concurrency", "category_ref": "52", "status": "gap",
             "importance": "core", "rationale": "Goroutines and channels.", "transfers_from": [],
             "transfer_note": "", "prerequisites": ["52"]},
            {"ref": "377", "name": "REST API", "category_ref": None, "status": "known", "importance": "core",
             "rationale": "Services expose HTTP APIs.", "transfers_from": ["377"], "transfer_note": "",
             "prerequisites": []},
            {"ref": "new:go-http-services", "name": "Go HTTP services", "category_ref": "52",
             "status": "transferable", "importance": "core", "rationale": "net/http handlers.",
             "transfers_from": ["33", "377"], "transfer_note": "Routing and middleware ideas carry over.",
             "prerequisites": ["52"]},
        ],
    }
    proposal.update(overrides)
    return proposal


def step(key, skills, prerequisites=(), hours=4.0, same=False, objective=None, title=None):
    return {
        "key": key,
        "title": title or key.replace("-", " ").title(),
        "kind": "foundation",
        "objective": objective or f"Objective of {key}",
        "skills": list(skills),
        "rationale": "Because.",
        "prerequisites": list(prerequisites),
        "effort_hours": hours,
        "outcome": "Can do it.",
        "practice": "Build it.",
        "completion_criteria": [f"Show {key}"],
        "same_meaning_as_current": same,
    }


def path_proposal(steps=None) -> dict:
    steps = steps or [
        step("go-basics", ["52"], hours=6),
        step("goroutines", ["x-go-concurrency"], ["go-basics"], hours=5),
        step("http-services", ["x-go-http-services"], ["go-basics"], hours=4),
    ]
    return {
        "title": "Go for backend engineers",
        "overview": "From Node.js to Go services.",
        "modules": [{"title": "Go", "objective": "Learn Go.", "steps": steps}],
    }
