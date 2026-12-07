"""Flashcards: deterministic scheduling, isolated per goal, never evidence."""

from datetime import datetime, timedelta, timezone as tz

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from ai.engine import FakeEngine
from learning import cards, srs, state
from learning.models import Flashcard, Review
from learning.tests.helpers import learner_with_path, lesson_payload
from planning.tests.factories import add_goal

NOW = datetime(2026, 12, 7, 12, tzinfo=tz.utc)


class SchedulerTests(SimpleTestCase):
    def run_grades(self, *grades):
        card = dict(interval_days=0.0, ease=2.5, reps=0, lapses=0)
        for g in grades:
            s = srs.schedule(**card, grade=g, now=NOW)
            card = dict(interval_days=s.interval_days, ease=s.ease, reps=s.reps, lapses=s.lapses)
        return s

    def test_successful_reviews_space_out(self):
        self.assertEqual([self.run_grades(*["good"] * n).interval_days for n in (1, 2, 3)], [1.0, 3.0, 7.5])

    def test_again_resets_soon_and_lowers_ease(self):
        s = self.run_grades("good", "good", "again")
        self.assertEqual((s.interval_days, s.reps, s.lapses, s.ease), (0, 0, 1, 2.3))
        self.assertEqual(s.due_at, NOW + timedelta(minutes=10))

    def test_easy_beats_good_and_ease_has_a_floor(self):
        self.assertGreater(self.run_grades("good", "good", "easy").interval_days, 7.5)
        self.assertEqual(self.run_grades(*["again"] * 10).ease, srs.MIN_EASE)


def card_set(n=6, prefix="Why"):
    return {"cards": [{"front": f"{prefix} {i}?", "back": f"Because {i}."} for i in range(n)]}


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class FlashcardFlowTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.goal, self.path = learner_with_path(self)
        self.step = self.path.steps.get(key="goroutines")

    def test_cards_need_a_lesson_then_are_generated_and_reviewed(self):
        self.client.post(reverse("cards_generate", args=[self.step.pk]))
        self.assertFalse(Flashcard.objects.exists())
        FakeEngine.script(lesson_payload(), card_set())
        self.client.post(reverse("lesson_generate", args=[self.step.pk]))
        self.client.post(reverse("cards_generate", args=[self.step.pk]))
        self.assertEqual(cards.stats(self.goal)["due"], 6)
        self.assertIn("How do goroutines run concurrently?", FakeEngine.calls[-1]["input"])
        before = [s.evidence for s in state.compute(self.path.analysis, self.path)]
        card = cards.due_cards(self.goal).first()
        self.client.post(reverse("card_review", args=[card.pk]), {"grade": "good"})
        card.refresh_from_db()
        self.assertEqual((card.reps, card.interval_days), (1, 1.0))
        self.assertEqual(Review.objects.get().grade, "good")
        self.assertEqual(cards.stats(self.goal)["due"], 5)
        self.assertEqual(before, [s.evidence for s in state.compute(self.path.analysis, self.path)])

    def test_duplicate_suggestions_are_rejected_and_cards_stay_in_their_goal(self):
        cards.add_card(self.step, "Why 0?", "Mine.")
        FakeEngine.script(lesson_payload(), card_set(), card_set(prefix="How"))
        self.client.post(reverse("lesson_generate", args=[self.step.pk]))
        self.client.post(reverse("cards_generate", args=[self.step.pk]))
        self.assertIn("duplicates an existing card", FakeEngine.calls[-1]["input"])
        self.assertEqual(Flashcard.objects.count(), 7)
        other = add_goal(self.goal.profile, name="Rust")
        response = self.client.get(reverse("flashcards", args=[other.pk]))
        self.assertContains(response, "No cards yet")

    def test_other_users_cannot_review_my_cards(self):
        from planning.tests.factories import go_learner

        card = cards.add_card(self.step, "Q", "A")
        self.client.force_login(go_learner("bo").user)
        self.assertEqual(self.client.post(reverse("card_review", args=[card.pk]), {"grade": "easy"}).status_code, 404)
