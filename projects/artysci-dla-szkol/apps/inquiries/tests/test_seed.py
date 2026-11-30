"""Seed data for inquiries (#235): three synthetic rows, the same after a second run and no
queued e-mail."""

from collections import Counter

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.artists.models import PublicationStatus
from apps.notifications.models import OutboxEmail

from ..models import Inquiry, InquiryRecipient, InquiryStatus

pytestmark = pytest.mark.django_db


def shape():
    return Counter(
        (inquiry.status, inquiry.recipients.count()) for inquiry in Inquiry.objects.all()
    )


def run_seed(capsys):
    call_command("seed")
    return capsys.readouterr().out


def test_seed_creates_three_inquiries_with_statuses_and_artist_counts(capsys):
    output = run_seed(capsys)
    assert Inquiry.objects.count() == 3
    assert shape() == Counter(
        {
            (InquiryStatus.DRAFT, 1): 1,
            (InquiryStatus.NEW, 1): 1,
            (InquiryStatus.NEW, 3): 1,
        }
    )
    assert "3 inquiries" in output


def test_seed_is_idempotent_for_inquiries_and_recipients(capsys):
    run_seed(capsys)
    inquiries = list(Inquiry.objects.order_by("pk").values_list("pk", flat=True))
    recipients = list(InquiryRecipient.objects.order_by("pk").values_list("pk", flat=True))
    output = run_seed(capsys)
    assert list(Inquiry.objects.order_by("pk").values_list("pk", flat=True)) == inquiries
    assert list(InquiryRecipient.objects.order_by("pk").values_list("pk", flat=True)) == recipients
    assert "0 inquiries" in output


def test_seed_queues_no_e_mail(capsys):
    run_seed(capsys)
    assert OutboxEmail.objects.count() == 0


def test_seeded_inquiries_use_future_dates_children_and_reserved_addresses(capsys):
    run_seed(capsys)
    today = timezone.localdate()
    for inquiry in Inquiry.objects.select_related("author"):
        assert inquiry.date_from > today
        if inquiry.date_to is not None:
            assert inquiry.date_to > today
        assert 20 <= inquiry.children_count <= 60
        assert inquiry.notes and "@" not in inquiry.notes
        assert inquiry.author.email.endswith("@example.invalid")
        for recipient in inquiry.recipients.select_related("artist__user"):
            assert recipient.artist.user.email.endswith("@example.invalid")
            assert recipient.artist.publication_status == PublicationStatus.PUBLISHED
