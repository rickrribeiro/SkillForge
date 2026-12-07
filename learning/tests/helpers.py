from django.urls import reverse

from ai.engine import FakeEngine
from planning.models import LearningPath, PathProposal
from planning.tests.factories import gap_proposal, go_learner, path_proposal


def learner_with_path(test, username="ana"):
    """Go learner with an applied 3-step plan, logged in on ``test.client``."""
    profile = go_learner(username)
    test.client.force_login(profile.user)
    FakeEngine.script(gap_proposal())
    test.client.post(reverse("gap_run"), {"mode": "ai"})
    FakeEngine.script(path_proposal())
    test.client.post(reverse("path_propose"), {"mode": "ai"})
    proposal = PathProposal.objects.filter(profile=profile).latest("created_at")
    test.client.post(reverse("path_proposal_decide", args=[proposal.pk]), {"decision": "apply"})
    return profile, LearningPath.objects.get(profile=profile, is_active=True)


def lesson_payload(question="How do goroutines run concurrently?"):
    sections = "\n\n".join(
        f"## Section {i}\n" + ("Explanation of the mechanism in depth. " * 40) for i in range(6)
    )
    return {
        "central_question": question,
        "content_markdown": sections + "\n\n```go\ngo work()\n```\n\n> [!ANSWER] Because.\n",
    }
