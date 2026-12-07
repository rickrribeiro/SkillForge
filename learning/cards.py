"""Flashcards (E7): AI suggests cards from the lesson; scheduling and review are pure code."""

from django.db import transaction
from django.utils import timezone

from ai.engine import run_task
from ai.errors import ValidationFailed
from learning import srs
from learning.models import Flashcard, Review
from learning.schemas import CardSet
from learning.services import current_lesson, learner_block
from planning.models import Step

MAX_BACK_CHARS = 700


def cards_for_step(step: Step):
    return Flashcard.objects.filter(step__in=step.lineage())


def cards_for_goal(goal):
    return Flashcard.objects.filter(step__path__goal=goal)


def due_cards(goal, now=None):
    return cards_for_goal(goal).filter(due_at__lte=now or timezone.now()).select_related("step")


def stats(goal) -> dict:
    cards = cards_for_goal(goal)
    return {"total": cards.count(), "due": due_cards(goal).count(), "reviewed": cards.filter(reps__gt=0).count()}


def add_card(step: Step, front: str, back: str, source=Flashcard.Source.LEARNER) -> Flashcard:
    return Flashcard.objects.create(step=step, front=front.strip(), back=back.strip(), source=source, due_at=timezone.now())


def _validate(count: int, existing: set[str]):
    def validate(result: CardSet) -> None:
        problems = []
        if len(result.cards) != count:
            problems.append(f"Write exactly {count} cards.")
        for i, card in enumerate(result.cards, 1):
            if not card.front.strip() or not card.back.strip():
                problems.append(f"Card {i} needs a front and a back.")
            if len(card.back) > MAX_BACK_CHARS:
                problems.append(f"Card {i}: keep the back under about 60 words.")
            if card.front.strip().lower() in existing:
                problems.append(f"Card {i} duplicates an existing card.")
        if problems:
            raise ValidationFailed(problems)

    return validate


def generate_cards(step: Step, count: int = 6) -> list[Flashcard]:
    """Raises AIError or ValueError (no lesson); nothing is stored on failure."""
    lesson = current_lesson(step)
    if not lesson:
        raise ValueError("Generate the masterclass first: cards are written from it.")
    existing = list(cards_for_step(step).values_list("front", flat=True))
    text = "\n\n".join([
        learner_block(step),
        f"## Step\n{step.title}: {step.objective}",
        f"## Masterclass\nCentral question: {lesson.central_question}\n\n{lesson.content_markdown}",
        "## Existing cards\n" + ("\n".join(f"- {f}" for f in existing) or "(none)"),
        f"## Write {count} cards.",
    ])
    result = run_task(
        "flashcards",
        input=text,
        schema=CardSet,
        user=step.path.goal.user,
        validate=_validate(count, {f.strip().lower() for f in existing}),
        timeout=120,
    )
    with transaction.atomic():
        return [add_card(step, c.front, c.back, Flashcard.Source.AI) for c in result.cards]


@transaction.atomic
def review(card: Flashcard, grade: str, now=None) -> Flashcard:
    if grade not in Review.Grade.values:
        raise ValueError("Unknown grade.")
    now = now or timezone.now()
    before = card.interval_days
    nxt = srs.schedule(
        interval_days=card.interval_days, ease=card.ease, reps=card.reps, lapses=card.lapses, grade=grade, now=now
    )
    card.interval_days, card.ease, card.reps, card.lapses, card.due_at = (
        nxt.interval_days, nxt.ease, nxt.reps, nxt.lapses, nxt.due_at,
    )
    card.last_reviewed_at = now
    card.save()
    Review.objects.create(card=card, grade=grade, interval_before=before, interval_after=nxt.interval_days)
    return card
