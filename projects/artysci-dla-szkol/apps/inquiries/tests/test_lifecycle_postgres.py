"""The artist sends an offer while the expiry job processes the same row (US-5.7): one of them
wins cleanly, never an offer on an `expired` row. Needs real row locks (skipped on SQLite)."""

import threading
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection, connections
from django.utils import timezone

from apps.notifications.models import OutboxEmail

from .. import lifecycle, services
from ..models import InquiryRecipient, RecipientStatus
from .test_decision import make_case, trio  # noqa: F401  (fixture)

pytestmark = [
    pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL"),
    pytest.mark.django_db(transaction=True),
]


def test_offer_and_expiry_in_parallel_never_leave_an_offer_on_an_expired_row(member, trio):  # noqa: F811
    inquiry, rows = make_case(member, trio)
    target = rows[0]
    # back to "new, unanswered for 15 days": the expiry job is due to take it
    target.offer_answer.delete()
    InquiryRecipient.objects.filter(pk=target.pk).update(status=RecipientStatus.NEW)
    inquiry.sent_at = timezone.now() - timedelta(days=15)
    inquiry.save(update_fields=["sent_at"])
    OutboxEmail.objects.all().delete()
    barrier = threading.Barrier(2)
    outcome = {}
    values = {
        "price_pln": Decimal("500.00"),
        "billing_form": "bill",
        "includes": "Występ",
        "valid_until": timezone.localdate() + timedelta(days=5),
    }

    def offer():
        try:
            barrier.wait()
            services.send_offer(target.artist.user, inquiry.pk, values)
            outcome["offer"] = "sent"
        except services.AnswerRefused:
            outcome["offer"] = "refused"
        finally:
            connections.close_all()

    def expire():
        try:
            barrier.wait()
            lifecycle.expire_overdue()
        finally:
            connections.close_all()

    threads = [threading.Thread(target=offer), threading.Thread(target=expire)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    final = InquiryRecipient.objects.get(pk=target.pk)
    received = OutboxEmail.objects.filter(kind="offer_received").count()
    expired = OutboxEmail.objects.filter(kind="inquiry_expired").count()
    if outcome["offer"] == "sent":
        assert final.status == RecipientStatus.OFFER_SENT
        assert (received, expired) == (1, 0)
    else:
        assert final.status == RecipientStatus.EXPIRED
        assert (received, expired) == (0, 2)
        assert not hasattr(final, "offer_answer")
