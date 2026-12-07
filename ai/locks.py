"""Single-flight guard for slow AI work, stored in the database (no extra infrastructure)."""

from contextlib import contextmanager
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from ai.models import InFlight

STALE_AFTER = timedelta(minutes=10)  # longer than any task timeout


class AlreadyRunning(Exception):
    def __init__(self, running: InFlight):
        self.running = running
        super().__init__(running.label)


def _fresh():
    return InFlight.objects.filter(started_at__gte=timezone.now() - STALE_AFTER)


@contextmanager
def single_flight(key: str, label: str):
    """Run the block only if no request is already running ``key``; raise AlreadyRunning otherwise."""
    InFlight.objects.filter(key=key, started_at__lt=timezone.now() - STALE_AFTER).delete()
    try:
        with transaction.atomic():
            row = InFlight.objects.create(key=key, label=label)
    except IntegrityError:
        running = _fresh().filter(key=key).first() or InFlight(key=key, label=label, started_at=timezone.now())
        raise AlreadyRunning(running)
    try:
        yield
    finally:
        InFlight.objects.filter(pk=row.pk).delete()


def running(*keys: str) -> list[InFlight]:
    return list(_fresh().filter(key__in=keys))


def tell_busy(request, exc: AlreadyRunning) -> None:
    """Message for a request refused because the same generation is already running."""
    from django.contrib import messages
    from django.utils.timesince import timesince

    messages.warning(
        request,
        f"{exc.running.label} is already running (started {timesince(exc.running.started_at)} ago). "
        "Nothing was started twice; reload this page in a moment to see the result.",
    )
