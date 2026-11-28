"""The outbox through the real Procrastinate tables (skipped on the SQLite fallback)."""

import pytest
from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob

from apps.notifications import services
from apps.notifications.models import Kind, OutboxEmail

pytestmark = [
    pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL"),
    pytest.mark.django_db(transaction=True),
]

ADDRESS = "pg.odbiorca@example.invalid"


def my_job(entry):
    return ProcrastinateJob.objects.get(
        task_name="notifications.send_email", args__outbox_id=entry.pk
    )


def run_due():
    call_command("worker", "--once")


def test_two_failures_then_success_with_growing_waits(monkeypatch):
    calls = []
    real = services.send_mail

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) <= 2:
            raise ConnectionRefusedError("down")
        return real(*args, **kwargs)

    monkeypatch.setattr(services, "send_mail", flaky)
    entry = services.queue_email("pg:retry", Kind.NEW_INQUIRY, ADDRESS, "Temat", "Treść")
    waits = []
    for attempt in (1, 2):
        run_due()
        job = my_job(entry)
        assert (job.status, job.attempts) == ("todo", attempt)
        waits.append(job.scheduled_at - timezone.now())
        ProcrastinateJob.objects.filter(pk=job.pk).update(scheduled_at=timezone.now())
    assert waits[1] > waits[0]
    run_due()
    entry.refresh_from_db()
    assert (entry.status, entry.attempts) == ("sent", 3)
    assert len(mail.outbox) == 1
    assert my_job(entry).status == "succeeded"


def test_always_failing_ends_failed_after_five_attempts(monkeypatch):
    def broken(*args, **kwargs):
        raise TimeoutError("down")

    monkeypatch.setattr(services, "send_mail", broken)
    entry = services.queue_email("pg:fail", Kind.NEW_INQUIRY, ADDRESS, "Temat", "Treść")
    for _ in range(7):  # two more runs than needed: nothing may be scheduled after attempt 5
        run_due()
        ProcrastinateJob.objects.filter(status="todo", args__outbox_id=entry.pk).update(
            scheduled_at=timezone.now()
        )
    entry.refresh_from_db()
    assert (entry.status, entry.attempts) == ("failed", 5)
    assert my_job(entry).status == "failed"
    assert OutboxEmail.objects.get(pk=entry.pk).body == ""


def test_same_key_twice_one_email():
    services.queue_email("pg:dup", Kind.NEW_INQUIRY, ADDRESS, "Temat", "Treść")
    services.queue_email("pg:dup", Kind.NEW_INQUIRY, ADDRESS, "Temat", "Treść")
    run_due()
    assert len(mail.outbox) == 1
    assert OutboxEmail.objects.filter(event_key="pg:dup").count() == 1
