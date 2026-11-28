"""Notification outbox (US-7.5): idempotency, retries, rollback, row lock, log hygiene."""

import asyncio
import logging

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.db import transaction
from procrastinate.contrib.django import app

from apps.core.testing import in_memory_queue
from apps.notifications import services
from apps.notifications.models import Kind, OutboxEmail
from apps.notifications.tasks import send_email

ADDRESS = "odbiorca.tajny@example.invalid"
SUBJECT = "Temat tajnej wiadomości"
BODY = "Treść tajnej wiadomości 12345"


@pytest.fixture
def queue():
    with in_memory_queue() as connector:
        yield connector


def run_worker():
    asyncio.run(app.run_worker_async(wait=False, install_signal_handlers=False))


def queue_one(key="evt:1", **kwargs):
    return services.queue_email(key, Kind.INSURANCE_EXPIRED, ADDRESS, SUBJECT, BODY, **kwargs)


def fail_backend(monkeypatch, times):
    """Make the e-mail backend raise `times` times, then work."""
    state = {"calls": 0}
    real = services.send_mail

    def flaky(*args, **kwargs):
        state["calls"] += 1
        if state["calls"] <= times:
            raise ConnectionRefusedError(f"cannot reach server for {ADDRESS}")
        return real(*args, **kwargs)

    monkeypatch.setattr(services, "send_mail", flaky)
    return state


@pytest.mark.django_db(transaction=True)
def test_same_event_key_twice_sends_one_email(queue):
    first = queue_one()
    second = queue_one()
    assert first is not None and second is None
    run_worker()
    assert len(mail.outbox) == 1
    assert OutboxEmail.objects.count() == 1
    assert len(queue.jobs) == 1


@pytest.mark.django_db(transaction=True)
def test_user_recipient_is_recorded_with_address(queue):
    user = get_user_model().objects.create_user(email=ADDRESS)
    services.queue_email("evt:user", Kind.NEW_INQUIRY, user, SUBJECT, BODY)
    run_worker()
    entry = OutboxEmail.objects.get()
    assert entry.user_id == user.pk and entry.address == ADDRESS
    assert mail.outbox[0].to == [ADDRESS]


@pytest.mark.django_db(transaction=True)
def test_success_marks_sent_and_clears_content(queue):
    queue_one()
    run_worker()
    entry = OutboxEmail.objects.get()
    assert entry.status == "sent" and entry.attempts == 1
    assert entry.sent_at and entry.last_attempt_at and entry.last_error_class == ""
    assert entry.subject == "" and entry.body == ""
    assert mail.outbox[0].subject == SUBJECT and mail.outbox[0].body == BODY


@pytest.mark.django_db(transaction=True)
def test_fails_twice_then_succeeds_with_growing_waits(queue, monkeypatch):
    fail_backend(monkeypatch, 2)
    queue_one()
    waits = []
    for attempt in (1, 2):
        run_worker()
        (job,) = queue.jobs.values()
        assert job["status"] == "todo" and job["attempts"] == attempt
        waits.append(job["scheduled_at"])
        job["scheduled_at"] = None  # pull the retry forward
    assert waits[1] > waits[0]
    run_worker()
    entry = OutboxEmail.objects.get()
    assert (entry.status, entry.attempts) == ("sent", 3)
    assert len(mail.outbox) == 1
    assert [j["status"] for j in queue.jobs.values()] == ["succeeded"]


@pytest.mark.django_db(transaction=True)
def test_always_failing_backend_ends_failed_after_5_attempts(queue, monkeypatch):
    fail_backend(monkeypatch, 99)
    queue_one()
    for _ in range(5):
        run_worker()
        (job,) = queue.jobs.values()
        job["scheduled_at"] = None
    entry = OutboxEmail.objects.get()
    assert (entry.status, entry.attempts) == ("failed", 5)
    assert entry.last_error_class == "ConnectionRefusedError"
    assert entry.subject == "" and entry.body == ""
    assert [j["status"] for j in queue.jobs.values()] == ["failed"]
    run_worker()  # nothing left to run
    assert OutboxEmail.objects.get().attempts == 5
    assert mail.outbox == []


@pytest.mark.django_db
def test_already_sent_record_is_not_sent_again():
    entry = OutboxEmail.objects.create(
        event_key="evt:done", kind=Kind.NEW_INQUIRY, address=ADDRESS, status="sent", attempts=1
    )
    assert services.send_queued(entry.pk) is False
    send_email(outbox_id=entry.pk)
    assert mail.outbox == []
    assert services.send_queued(999999) is False


@pytest.mark.django_db
def test_rerun_after_success_sends_nothing():
    entry = queue_one()
    assert services.send_queued(entry.pk) is True
    assert services.send_queued(entry.pk) is False
    assert len(mail.outbox) == 1


@pytest.mark.django_db
def test_send_takes_a_row_lock(monkeypatch):
    entry = queue_one()
    seen = []
    real = services.OutboxEmail.objects.select_for_update

    def spy():
        seen.append(True)
        return real()

    monkeypatch.setattr(services.OutboxEmail.objects, "select_for_update", spy)
    services.send_queued(entry.pk)
    assert seen == [True]


@pytest.mark.django_db(transaction=True)
def test_rollback_leaves_no_record_and_sends_nothing(queue):
    with pytest.raises(RuntimeError), transaction.atomic():
        queue_one()
        raise RuntimeError("caller fails")
    run_worker()
    assert OutboxEmail.objects.count() == 0
    assert queue.jobs == {}
    assert mail.outbox == []


@pytest.mark.django_db(transaction=True)
def test_job_is_deferred_only_after_commit(queue):
    with transaction.atomic():
        queue_one()
        assert queue.jobs == {}
    assert len(queue.jobs) == 1


@pytest.mark.django_db(transaction=True)
def test_job_args_hold_only_the_record_id(queue):
    entry = queue_one()
    (job,) = queue.jobs.values()
    assert job["args"] == {"outbox_id": entry.pk}
    assert ADDRESS not in repr(queue.jobs) and BODY not in repr(queue.jobs)


@pytest.mark.django_db(transaction=True)
def test_logs_carry_no_address_or_content(queue, monkeypatch, caplog):
    fail_backend(monkeypatch, 1)
    with caplog.at_level(logging.DEBUG):
        queue_one()
        queue_one()  # duplicate
        run_worker()
        (job,) = queue.jobs.values()
        job["scheduled_at"] = None
        run_worker()
    assert OutboxEmail.objects.get().status == "sent"
    text = "\n".join(r.getMessage() + " " + str(r.__dict__.get("args", "")) for r in caplog.records)
    assert any("outbox sent" in r.getMessage() for r in caplog.records)
    assert any("outbox send failed" in r.getMessage() for r in caplog.records)
    for secret in (ADDRESS, "tajny", BODY, SUBJECT):
        assert secret not in text


@pytest.mark.django_db
def test_backend_error_text_never_reaches_the_job_exception(monkeypatch):
    fail_backend(monkeypatch, 1)
    entry = queue_one()
    with pytest.raises(services.SendFailed) as caught:
        services.send_queued(entry.pk)
    assert str(caught.value) == "ConnectionRefusedError"
    assert caught.value.__suppress_context__


def test_retry_policy_is_five_attempts():
    # Procrastinate counts retries: 4 retries after the first run = 5 attempts.
    assert send_email.retry_strategy.max_attempts == 4
    assert send_email.queue == "email"
