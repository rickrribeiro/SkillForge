"""Single-flight guard for slow AI work, stored in the database (no extra infrastructure)."""

import os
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


def _alive(pid: int) -> bool:
    if not pid:
        return True  # unknown owner: only the age rule applies
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def clear_abandoned(key: str | None = None) -> int:
    """Delete guards that are too old or whose process is gone. Returns how many were removed."""
    rows = InFlight.objects.all() if key is None else InFlight.objects.filter(key=key)
    dead = [r.pk for r in rows if r.started_at < timezone.now() - STALE_AFTER or not _alive(r.pid)]
    return InFlight.objects.filter(pk__in=dead).delete()[0] if dead else 0


def _fresh():
    clear_abandoned()
    return InFlight.objects.filter(started_at__gte=timezone.now() - STALE_AFTER)


def touch(key: str) -> None:
    """Heartbeat for long multi-call work (e.g. a full lesson review), so it is not taken for abandoned."""
    InFlight.objects.filter(key=key, pid=os.getpid()).update(started_at=timezone.now())


@contextmanager
def single_flight(key: str, label: str):
    """Run the block only if no request is already running ``key``; raise AlreadyRunning otherwise."""
    clear_abandoned(key)
    try:
        with transaction.atomic():
            row = InFlight.objects.create(key=key, label=label, pid=os.getpid())
    except IntegrityError:
        running = _fresh().filter(key=key).first() or InFlight(key=key, label=label, started_at=timezone.now())
        raise AlreadyRunning(running) from None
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
