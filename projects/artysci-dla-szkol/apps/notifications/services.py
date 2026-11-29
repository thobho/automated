"""Notification outbox: any app hands an e-mail over with `queue_email`; a background job sends it.

Content handling (D132): subject, text and HTML body sit in the outbox row only until the row is
`sent` or `failed`, then they are emptied. Logs carry ids, kinds and error classes, never
addresses or text.
"""

import logging

from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.utils import timezone

from .models import OutboxEmail

logger = logging.getLogger("apps.notifications")

MAX_ATTEMPTS = 5


class SendFailed(Exception):
    """The e-mail backend failed; the message is the original exception's class name."""


def queue_email(
    event_key: str,
    kind: str,
    user_or_address,
    subject: str,
    text_body: str,
    html_body: str = "",
):
    """Record one e-mail for the event and send it in the background after the caller commits.

    `user_or_address` is a user (its current address is used) or an address string. The optional
    `html_body` is sent as the HTML alternative and held and cleared like the text. A second call
    with the same `event_key` creates and sends nothing. Returns the new record, or None when the
    event already has one.
    """
    if isinstance(user_or_address, str):
        user, address = None, user_or_address
    else:
        user, address = user_or_address, user_or_address.email
    entry, created = OutboxEmail.objects.get_or_create(
        event_key=event_key,
        defaults={
            "kind": kind,
            "user": user,
            "address": address,
            "subject": subject,
            "body": text_body,
            "html_body": html_body,
        },
    )
    if not created:
        logger.info("outbox duplicate event ignored kind=%s", kind)
        return None

    from apps.core import jobs

    from . import tasks  # tasks import this module

    entry_id = entry.pk
    transaction.on_commit(
        lambda: jobs.enqueue(
            tasks.send_email, idempotency_key=f"notifications.send.{entry_id}", outbox_id=entry_id
        )
    )
    return entry


def _clear_content(entry: OutboxEmail) -> None:
    entry.subject = ""
    entry.body = ""
    entry.html_body = ""


def _send(entry: OutboxEmail) -> None:
    """Text first, the HTML as an alternative when there is one (D26, D91: Django's backend)."""
    message = EmailMultiAlternatives(entry.subject, entry.body, None, [entry.address])
    if entry.html_body:
        message.attach_alternative(entry.html_body, "text/html")
    message.send()


def send_queued(outbox_id: int) -> bool:
    """One attempt for a record, under a row lock. True when an e-mail was sent now.

    A record that is not `queued` (already sent or failed) is left alone. A backend error is
    recorded (class name only) and raised again so the job retries; after `MAX_ATTEMPTS` the
    record becomes `failed` and the error is still raised (the job runs out of retries).
    """
    error: Exception | None = None
    with transaction.atomic():
        entry = OutboxEmail.objects.select_for_update().filter(pk=outbox_id).first()
        if entry is None or entry.status != OutboxEmail.Status.QUEUED:
            return False
        now = timezone.now()
        entry.attempts += 1
        entry.last_attempt_at = now
        try:
            _send(entry)
        except Exception as exc:  # noqa: BLE001 - any backend failure is retried
            error = exc
            entry.last_error_class = type(exc).__name__
            if entry.attempts >= MAX_ATTEMPTS:
                entry.status = OutboxEmail.Status.FAILED
                _clear_content(entry)
        else:
            entry.status = OutboxEmail.Status.SENT
            entry.sent_at = now
            entry.last_error_class = ""
            _clear_content(entry)
        entry.save()
    if error is not None:
        logger.warning(
            "outbox send failed id=%s kind=%s attempt=%s error=%s status=%s",
            entry.pk,
            entry.kind,
            entry.attempts,
            entry.last_error_class,
            entry.status,
        )
        # A fresh exception with the class name only: SMTP errors can quote the address, and
        # Procrastinate logs and stores the traceback of whatever the task raises.
        raise SendFailed(type(error).__name__) from None
    logger.info("outbox sent id=%s kind=%s attempt=%s", entry.pk, entry.kind, entry.attempts)
    return True
