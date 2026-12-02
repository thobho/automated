"""Seed data for inquiries (#235, #254): four synthetic rows, a demo offer, a decline, read
marks and an accepted inquiry whose performance date has passed; the same after a second run
and no queued e-mail."""

from collections import Counter
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db.models import Count
from django.utils import timezone

from apps.analytics.models import Event
from apps.artists.models import PublicationStatus
from apps.notifications.models import OutboxEmail

from .. import services
from ..models import (
    BillingForm,
    DateKind,
    DeclineReason,
    Inquiry,
    InquiryRecipient,
    InquiryStatus,
    PerformanceAnswer,
    RecipientDecline,
    RecipientOffer,
    RecipientStatus,
)

pytestmark = pytest.mark.django_db


def shape():
    return Counter(
        (inquiry.status, inquiry.recipients.count()) for inquiry in Inquiry.objects.all()
    )


def run_seed(capsys):
    call_command("seed")
    return capsys.readouterr().out


def counts():
    return (
        Inquiry.objects.count(),
        InquiryRecipient.objects.count(),
        RecipientOffer.objects.count(),
        RecipientDecline.objects.count(),
    )


def sent_inquiries_by_recipients(recipients):
    return (
        Inquiry.objects.filter(status=InquiryStatus.NEW)
        .annotate(recipient_count=Count("recipients"))
        .get(recipient_count=recipients)
    )


def test_seed_creates_four_inquiries_with_statuses_and_artist_counts(capsys):
    output = run_seed(capsys)
    assert Inquiry.objects.count() == 4
    assert shape() == Counter(
        {
            (InquiryStatus.DRAFT, 1): 1,
            (InquiryStatus.NEW, 1): 1,
            (InquiryStatus.NEW, 3): 1,
            (InquiryStatus.ACCEPTED, 1): 1,
        }
    )
    assert "4 inquiries" in output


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


def test_seeded_inquiries_use_synthetic_dates_children_and_reserved_addresses(capsys):
    run_seed(capsys)
    today = timezone.localdate()
    for inquiry in Inquiry.objects.select_related("author"):
        if inquiry.status == InquiryStatus.ACCEPTED:
            assert inquiry.date_from == today - timedelta(days=2)
        else:
            assert inquiry.date_from > today
        if inquiry.date_to is not None:
            assert inquiry.date_to > today
        assert 20 <= inquiry.children_count <= 60
        assert inquiry.notes and "@" not in inquiry.notes
        assert inquiry.author.email.endswith("@example.invalid")
        for recipient in inquiry.recipients.select_related("artist__user"):
            assert recipient.artist.user.email.endswith("@example.invalid")
            assert recipient.artist.publication_status == PublicationStatus.PUBLISHED


def test_seed_writes_one_offer_and_one_decline_on_the_three_artist_inquiry(capsys):
    run_seed(capsys)
    today = timezone.localdate()

    assert RecipientOffer.objects.filter(recipient__status=RecipientStatus.OFFER_SENT).count() == 1
    assert RecipientDecline.objects.count() == 1
    assert InquiryRecipient.objects.filter(status=RecipientStatus.OFFER_SENT).count() == 1
    assert InquiryRecipient.objects.filter(status=RecipientStatus.DECLINED).count() == 1

    inquiry = sent_inquiries_by_recipients(3)
    first, second, third = inquiry.recipients.select_related("offer_answer").order_by("pk")

    assert first.status == RecipientStatus.OFFER_SENT
    offer = first.offer_answer
    assert offer.price_pln == Decimal("1500.00")
    assert offer.billing_form == BillingForm.VAT_INVOICE
    assert offer.includes and offer.conditions
    assert "@" not in offer.includes and "@" not in offer.conditions
    assert offer.proposed_date == inquiry.date_from > today
    assert offer.valid_until > today

    assert second.status == RecipientStatus.DECLINED
    decline = second.decline_answer
    assert decline.reason == DeclineReason.OUT_OF_AREA
    assert decline.comment == ""

    # the third recipient stays new and unread, with no answer
    assert third.status == RecipientStatus.NEW
    assert third.read_at is None
    assert not RecipientOffer.objects.filter(recipient=third).exists()
    assert not RecipientDecline.objects.filter(recipient=third).exists()


def test_seed_marks_the_single_artist_inquiry_as_read(capsys):
    run_seed(capsys)
    inquiry = sent_inquiries_by_recipients(1)
    recipient = inquiry.recipients.get()
    assert recipient.read_at is not None
    assert recipient.status == RecipientStatus.NEW


def accepted_inquiry():
    return Inquiry.objects.filter(status=InquiryStatus.ACCEPTED).select_related("author").get()


def test_seed_creates_one_accepted_inquiry_with_an_offer_for_two_days_ago(capsys):
    outbox_before = OutboxEmail.objects.count()
    run_seed(capsys)
    today = timezone.localdate()
    inquiry = accepted_inquiry()
    recipient = inquiry.recipients.select_related("artist__user", "offer_answer").get()

    assert inquiry.date_kind == DateKind.SPECIFIC
    assert inquiry.date_from == today - timedelta(days=2)
    assert inquiry.sent_at is not None
    assert timezone.localtime(inquiry.sent_at).date() == today - timedelta(days=20)
    assert inquiry.author.email.endswith("@example.invalid")

    assert recipient.status == RecipientStatus.ACCEPTED
    assert recipient.is_chosen
    assert recipient.artist.user.email.endswith("@example.invalid")

    offer = recipient.offer_answer
    assert offer.price_pln == Decimal("900.00")
    assert offer.billing_form == BillingForm.BILL
    assert offer.includes and offer.conditions
    assert "@" not in offer.includes and "@" not in offer.conditions
    assert offer.proposed_date == today - timedelta(days=2)
    assert offer.valid_until == today - timedelta(days=6)

    assert services.performance_date(recipient) == today - timedelta(days=2)
    assert not PerformanceAnswer.objects.filter(recipient=recipient).exists()
    assert OutboxEmail.objects.count() == outbox_before


def test_seed_is_idempotent_for_the_accepted_inquiry(capsys):
    outbox_before = OutboxEmail.objects.count()
    run_seed(capsys)
    inquiry = accepted_inquiry()
    recipient = inquiry.recipients.get()
    offer = RecipientOffer.objects.get(recipient=recipient)
    before = counts()
    output = run_seed(capsys)
    assert counts() == before
    assert accepted_inquiry().pk == inquiry.pk
    assert inquiry.recipients.get().pk == recipient.pk
    assert RecipientOffer.objects.get(recipient=recipient).pk == offer.pk
    assert OutboxEmail.objects.count() == outbox_before
    assert "0 inquiries" in output


def test_seed_is_idempotent_for_answers_and_read_marks(capsys):
    run_seed(capsys)
    before = counts()
    statuses = list(InquiryRecipient.objects.order_by("pk").values_list("status", "read_at"))
    output = run_seed(capsys)
    assert counts() == before
    after_statuses = list(InquiryRecipient.objects.order_by("pk").values_list("status", "read_at"))
    assert after_statuses == statuses
    assert "0 inquiries" in output


def test_seed_backfills_answers_and_read_marks_on_an_already_seeded_database(capsys):
    run_seed(capsys)
    RecipientOffer.objects.all().delete()
    RecipientDecline.objects.all().delete()
    InquiryRecipient.objects.update(status=RecipientStatus.NEW, read_at=None)
    Inquiry.objects.filter(status=InquiryStatus.ACCEPTED).update(status=InquiryStatus.NEW)

    output = run_seed(capsys)

    assert "0 inquiries" in output
    assert RecipientOffer.objects.count() == 2
    assert RecipientDecline.objects.count() == 1
    assert InquiryRecipient.objects.filter(status=RecipientStatus.OFFER_SENT).count() == 1
    assert InquiryRecipient.objects.filter(status=RecipientStatus.DECLINED).count() == 1
    assert InquiryRecipient.objects.filter(status=RecipientStatus.ACCEPTED).count() == 1
    assert Inquiry.objects.filter(status=InquiryStatus.ACCEPTED).count() == 1
    assert sent_inquiries_by_recipients(1).recipients.get().read_at is not None


def test_seed_keeps_the_outbox_count_and_records_no_answer_events(capsys):
    outbox_before = OutboxEmail.objects.count()
    run_seed(capsys)
    assert OutboxEmail.objects.count() == outbox_before
    assert not Event.objects.filter(
        name__in=("offer_sent", "inquiry_declined", "offer_accepted")
    ).exists()
