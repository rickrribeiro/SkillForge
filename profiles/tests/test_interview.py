from django.test import TestCase, override_settings
from django.urls import reverse

from ai.engine import FakeEngine
from ai.errors import AIError, FailureKind
from planning.tests.factories import go_learner
from profiles import interview as service
from profiles.models import Interview


def ask(question):
    return {"done": False, "question": question, "why": "Changes scope.", "suggested_answers": ["A", "B"],
            "briefing": "", "granularity": "balanced", "open_assumptions": ["New codebase"]}


def done(briefing="**Goal and scope**\nGo HTTP services."):
    return {"done": True, "question": "", "why": "", "suggested_answers": [], "briefing": briefing,
            "granularity": "focused", "open_assumptions": []}


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class InterviewTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.profile = go_learner()
        self.client.force_login(self.profile.user)

    def act(self, action, **data):
        return self.client.post(reverse("profile_interview_action", args=[self.profile.pk]), {"action": action, **data})

    def test_adaptive_flow_skip_and_save_briefing(self):
        FakeEngine.script(ask("New or existing codebase?"), ask("Deadline?"), done())
        self.act("start")
        self.act("answer", answer="Existing codebase")
        self.act("skip")
        interview = Interview.objects.get()
        self.assertEqual(interview.status, Interview.Status.FINISHED)
        self.assertIn("(skipped by the learner)", FakeEngine.calls[2]["input"])
        self.act("save", briefing="Edited briefing", granularity="focused")
        self.profile.refresh_from_db()
        self.assertEqual((self.profile.briefing, self.profile.granularity), ("Edited briefing", "focused"))

    def test_question_cap_forces_finish(self):
        interview = Interview.objects.create(goal=self.profile, turns=[
            t for i in range(Interview.MAX_QUESTIONS)
            for t in ({"role": "interviewer", "text": f"Q{i}"}, {"role": "learner", "text": "a", "skipped": False})
        ])
        interview.turns.append({"role": "interviewer", "text": "Last?"})
        interview.save()
        FakeEngine.script(done())
        service.answer(interview, "answer")
        self.assertIn("FINISH NOW", FakeEngine.calls[0]["input"])

    def test_failure_keeps_answers_and_offers_manual_briefing(self):
        FakeEngine.script(ask("Scope?"), AIError(FailureKind.USAGE_LIMIT))
        self.act("start")
        response = self.client.post(
            reverse("profile_interview_action", args=[self.profile.pk]), {"action": "answer", "answer": "APIs"}, follow=True
        )
        self.assertContains(response, "Your answers are kept")
        self.assertContains(response, "Write it myself")
        self.assertEqual(Interview.objects.get().turns[-1]["text"], "APIs")
        self.act("manual")
        self.assertIn("Scope? — APIs", Interview.objects.get().briefing)

    def test_failed_start_creates_nothing(self):
        FakeEngine.script(AIError(FailureKind.UNAVAILABLE), AIError(FailureKind.UNAVAILABLE))
        self.act("start")
        self.assertFalse(Interview.objects.exists())

    def test_recommendation_is_deterministic(self):
        rec = service.recommend(self.profile)
        self.assertTrue(rec.recommended)  # demo learner has no experience summary
        self.assertTrue(any("experience" in r for r in rec.reasons))
