"""Two members accept different offers at the same time (US-5.5): exactly one wins. Needs real row
locks, so it is skipped on the SQLite fallback."""

import threading

import pytest
from django.db import connection, connections

from apps.notifications.models import OutboxEmail

from .. import services
from ..models import InquiryRecipient, RecipientStatus
from .test_decision import make_case, trio  # noqa: F401  (fixture)

pytestmark = [
    pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL"),
    pytest.mark.django_db(transaction=True),
]


def test_parallel_accepts_of_two_offers_let_exactly_one_through(member, trio):  # noqa: F811
    inquiry, rows = make_case(member, trio)
    barrier = threading.Barrier(2)
    results = []

    def accept(row):
        try:
            barrier.wait()
            services.accept_offer(member.user, inquiry.pk, row.pk)
            results.append("ok")
        except services.DecisionRefused:
            results.append("refused")
        finally:
            connections.close_all()

    threads = [threading.Thread(target=accept, args=(row,)) for row in rows[:2]]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(results) == ["ok", "refused"]
    final = [InquiryRecipient.objects.get(pk=r.pk).status for r in rows[:2]]
    assert sorted(final) == [RecipientStatus.ACCEPTED, RecipientStatus.REJECTED]
    assert OutboxEmail.objects.filter(kind="offer_accepted").count() == 2
    assert OutboxEmail.objects.filter(kind="other_artist_chosen").count() == 1
