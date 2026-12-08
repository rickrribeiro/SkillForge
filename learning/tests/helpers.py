from django.urls import reverse

from ai.engine import FakeEngine
from planning.models import LearningPath, PathProposal
from planning.tests.factories import gap_proposal, go_learner, path_proposal


def learner_with_path(test, username="ana"):
    """Go learner with an applied 3-step plan, logged in on ``test.client``."""
    profile = go_learner(username)
    test.client.force_login(profile.user)
    FakeEngine.script(gap_proposal())
    test.client.post(reverse("gap_run", args=[profile.pk]), {"mode": "ai"})
    FakeEngine.script(path_proposal())
    test.client.post(reverse("path_propose", args=[profile.pk]), {"mode": "ai"})
    proposal = PathProposal.objects.filter(goal=profile).latest("created_at")
    test.client.post(reverse("path_proposal_decide", args=[proposal.pk]), {"decision": "apply"})
    return profile, LearningPath.objects.get(goal=profile, is_active=True)


def lesson_payload(question="How do goroutines run concurrently?"):
    sections = "\n\n".join(
        f"## Section {i}\n" + ("Explanation of the mechanism in depth. " * 40) for i in range(6)
    )
    return {
        "central_question": question,
        "content_markdown": sections + "\n\n```go\ngo work()\n```\n\n> [!ANSWER] Because.\n",
    }


def exercise_set(n=3):
    return {"exercises": [
        {"kind": kind, "title": f"Exercise {i}", "prompt_markdown": f"Explain thing {i}.",
         "criteria": ["Explains blocking", "Mentions the receiver"], "hint": "Think about who waits.",
         "reference_answer": f"SECRET-REFERENCE-{i}"}
        for i, kind in zip(range(n), ["conceptual", "code_reading", "implementation"], strict=False)
    ]}


def assessment(verdict="partial", action="extra_exercise", remedial=None):
    met = "met" if verdict == "correct" else "partial"
    return {
        "verdict": verdict,
        "criteria_results": [
            {"criterion": "Explains blocking", "result": "met", "evidence": "says send waits"},
            {"criterion": "Mentions the receiver", "result": met, "evidence": "receiver not named"},
        ],
        "feedback": "Good start.",
        "misconception": "" if verdict == "correct" else "Thinks sends never block",
        "difficulty": "" if verdict == "correct" else "unbuffered channel blocking",
        "recommended_action": "none" if verdict == "correct" else action,
        "action_rationale": "" if verdict == "correct" else "Partial grasp of blocking.",
        "remedial_step": remedial,
    }
