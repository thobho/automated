"""Reminder, expiry and the performance question (US-5.7, D22): helper, the three jobs with a
fixed clock, the answer service and the page per role."""

from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.analytics.models import Event
from apps.notifications.models import OutboxEmail

from .. import lifecycle, services
from ..models import (
    DateKind,
    InquiryRecipient,
    PerformanceAnswer,
    RecipientOffer,
    RecipientStatus,
)
from .conftest import logged_in
from .test_decision import SECRET_NOTE, make_case, trio  # noqa: F401  (fixture)

pytestmark = pytest.mark.django_db


def mails(kind):
    return OutboxEmail.objects.filter(kind=kind)


def status(row):
    return InquiryRecipient.objects.get(pk=row.pk).status


def sent_ago(inquiry, **delta):
    inquiry.sent_at = timezone.now() - timedelta(**delta)
    inquiry.save(update_fields=["sent_at"])


def accepted_case(member, trio, *, proposed=None):  # noqa: F811
    """An accepted offer (row 0) whose proposed date is `proposed` days from today."""
    inquiry, rows = make_case(member, trio)
    services.accept_offer(member.user, inquiry.pk, rows[0].pk)
    RecipientOffer.objects.filter(recipient=rows[0]).update(
        proposed_date=None if proposed is None else timezone.localdate() + timedelta(days=proposed)
    )
    OutboxEmail.objects.all().delete()
    Event.objects.all().delete()
    return inquiry, rows[0]


# --- performance_date ----------------------------------------------------------


def test_performance_date_prefers_the_proposed_date(member, trio):  # noqa: F811
    inquiry, row = accepted_case(member, trio, proposed=-3)
    row = InquiryRecipient.objects.select_related("inquiry", "offer_answer").get(pk=row.pk)
    assert services.performance_date(row) == timezone.localdate() - timedelta(days=3)


def test_performance_date_falls_back_to_the_inquiry_dates(member, trio):  # noqa: F811
    inquiry, row = accepted_case(member, trio)
    today = timezone.localdate()
    inquiry.date_kind, inquiry.date_from = DateKind.SPECIFIC, today
    inquiry.save()
    row = InquiryRecipient.objects.get(pk=row.pk)
    assert services.performance_date(row) == today
    inquiry.date_kind, inquiry.date_to = DateKind.RANGE, today + timedelta(days=2)
    inquiry.save()
    row = InquiryRecipient.objects.get(pk=row.pk)
    assert services.performance_date(row) == today + timedelta(days=2)


def test_performance_date_is_none_for_flexible_without_proposed_date(member, trio):  # noqa: F811
    _, row = accepted_case(member, trio)
    assert services.performance_date(InquiryRecipient.objects.get(pk=row.pk)) is None


# --- reminder ------------------------------------------------------------------


def test_reminder_after_48_hours_is_sent_once(member, trio):  # noqa: F811
    inquiry, rows = make_case(member, trio)
    InquiryRecipient.objects.filter(pk=rows[0].pk).update(status=RecipientStatus.NEW)
    sent_ago(inquiry, hours=49)
    assert lifecycle.send_reminders() == 1
    assert lifecycle.send_reminders() == 0
    reminder = mails("inquiry_reminder")
    assert reminder.count() == 1
    assert reminder.get().user_id == rows[0].artist.user_id


def test_no_reminder_before_48_hours_or_after_an_offer(member, trio):  # noqa: F811
    inquiry, rows = make_case(member, trio)  # rows 0 and 1 sent offers, row 2 declined
    sent_ago(inquiry, hours=49)
    assert lifecycle.send_reminders() == 0
    InquiryRecipient.objects.filter(pk=rows[0].pk).update(status=RecipientStatus.NEW)
    sent_ago(inquiry, hours=47)
    assert lifecycle.send_reminders() == 0
    assert mails("inquiry_reminder").count() == 0


# --- expiry --------------------------------------------------------------------


def test_unanswered_inquiry_expires_and_both_sides_hear_once(member, trio):  # noqa: F811
    inquiry, rows = make_case(member, trio)
    InquiryRecipient.objects.filter(pk=rows[0].pk).update(status=RecipientStatus.NEW)
    sent_ago(inquiry, days=14, hours=1)
    assert lifecycle.expire_overdue() == 1
    assert lifecycle.expire_overdue() == 0
    assert status(rows[0]) == RecipientStatus.EXPIRED
    assert status(rows[1]) == RecipientStatus.OFFER_SENT
    sent = mails("inquiry_expired")
    assert sorted(sent.values_list("event_key", flat=True)) == [
        f"inquiry_expired:{rows[0].pk}:artist",
        f"inquiry_expired:{rows[0].pk}:institution",
    ]
    assert {m.user_id for m in sent} == {rows[0].artist.user_id, member.user_id}
    assert "wygasło" in sent[0].body or "wygasło" in sent[1].body
    for mail in sent:
        assert SECRET_NOTE not in mail.body
        assert "zł" not in mail.body
    event = Event.objects.get(name="inquiry_expired")
    assert event.properties == {"inquiry_id": inquiry.pk, "what": "inquiry"}


def test_inquiry_is_not_expired_before_14_days(member, trio):  # noqa: F811
    inquiry, rows = make_case(member, trio)
    InquiryRecipient.objects.filter(pk=rows[0].pk).update(status=RecipientStatus.NEW)
    sent_ago(inquiry, days=13, hours=23)
    assert lifecycle.expire_overdue() == 0
    assert status(rows[0]) == RecipientStatus.NEW


def test_offer_expires_the_day_after_valid_until(member, trio):  # noqa: F811
    inquiry, rows = make_case(member, trio)
    today = timezone.localdate()
    RecipientOffer.objects.filter(recipient=rows[0]).update(valid_until=today - timedelta(days=1))
    RecipientOffer.objects.filter(recipient=rows[1]).update(valid_until=today)
    assert lifecycle.expire_overdue() == 1
    assert status(rows[0]) == RecipientStatus.EXPIRED
    assert status(rows[1]) == RecipientStatus.OFFER_SENT
    mail = mails("inquiry_expired").first()
    assert "Oferta wygasła" in mail.body
    assert "1200" not in mail.body and "900" not in mail.body
    assert Event.objects.get(name="inquiry_expired").properties["what"] == "offer"


def test_expired_offer_can_no_longer_be_accepted(member, trio):  # noqa: F811
    inquiry, rows = make_case(member, trio)
    RecipientOffer.objects.filter(recipient=rows[0]).update(
        valid_until=timezone.localdate() - timedelta(days=1)
    )
    lifecycle.expire_overdue()
    with pytest.raises(services.DecisionRefused):
        services.accept_offer(member.user, inquiry.pk, rows[0].pk)


# --- the performance question --------------------------------------------------


def test_both_sides_are_asked_once_the_day_after(member, trio):  # noqa: F811
    inquiry, row = accepted_case(member, trio, proposed=-1)
    assert lifecycle.ask_performance_questions() == 1
    assert lifecycle.ask_performance_questions() == 0
    sent = mails("performance_check")
    assert {m.user_id for m in sent} == {row.artist.user_id, member.user_id}
    assert sent.count() == 2


def test_nobody_is_asked_before_the_date_or_for_a_flexible_inquiry(member, trio):  # noqa: F811
    _, row = accepted_case(member, trio)  # flexible, no proposed date
    assert lifecycle.ask_performance_questions() == 0
    RecipientOffer.objects.filter(recipient=row).update(
        proposed_date=timezone.localdate()  # today is not yesterday
    )
    assert lifecycle.ask_performance_questions() == 0
    assert mails("performance_check").count() == 0


# --- the answer (D22) ----------------------------------------------------------


def past_case(member, trio):  # noqa: F811
    inquiry, row = accepted_case(member, trio, proposed=-1)
    return inquiry, row


def test_artist_answer_is_stored_but_does_not_change_the_status(member, trio):  # noqa: F811
    inquiry, row = past_case(member, trio)
    case = lifecycle.answer_performance(row.artist.user, inquiry.pk, True)
    assert case.mine.performed is True
    assert status(row) == RecipientStatus.ACCEPTED
    assert Event.objects.filter(name="performance_confirmed").count() == 0
    # the institution sees the artist's answer
    page = logged_in(member.user).get(reverse("inquiries:performance", args=[inquiry.pk]))
    assert page.status_code == 200
    assert b"answer-artist" in page.content
    assert lifecycle.performance_case(member.user, inquiry.pk).other.performed is True


def test_institution_yes_confirms_and_records_one_event(member, trio):  # noqa: F811
    inquiry, row = past_case(member, trio)
    lifecycle.answer_performance(row.artist.user, inquiry.pk, True)
    lifecycle.answer_performance(member.user, inquiry.pk, True)
    assert status(row) == RecipientStatus.PERFORMED
    event = Event.objects.get(name="performance_confirmed")
    assert event.properties == {"inquiry_id": inquiry.pk}


def test_institution_no_means_not_performed_and_no_event(member, trio):  # noqa: F811
    inquiry, row = past_case(member, trio)
    lifecycle.answer_performance(member.user, inquiry.pk, False)
    assert status(row) == RecipientStatus.NOT_PERFORMED
    assert Event.objects.filter(name="performance_confirmed").count() == 0


def test_a_second_answer_from_the_same_side_is_refused(member, trio):  # noqa: F811
    inquiry, row = past_case(member, trio)
    lifecycle.answer_performance(member.user, inquiry.pk, True)
    with pytest.raises(lifecycle.PerformanceRefused) as refused:
        lifecycle.answer_performance(member.user, inquiry.pk, False)
    assert "odpowiedziałeś" in str(refused.value)
    assert status(row) == RecipientStatus.PERFORMED
    assert PerformanceAnswer.objects.filter(recipient=row, side="institution").count() == 1


def test_future_performance_is_not_open(member, trio):  # noqa: F811
    inquiry, row = accepted_case(member, trio, proposed=2)
    assert lifecycle.answer_performance(member.user, inquiry.pk, True) is None
    assert lifecycle.performance_case(row.artist.user, inquiry.pk) is None
    assert PerformanceAnswer.objects.count() == 0


# --- views per role ------------------------------------------------------------


def test_view_roles(member, other_member, trio):  # noqa: F811
    inquiry, row = past_case(member, trio)
    url = reverse("inquiries:performance", args=[inquiry.pk])
    assert logged_in(member.user).get(url).status_code == 200
    assert logged_in(row.artist.user).get(url).status_code == 200
    assert logged_in(other_member.user).get(url).status_code == 404
    assert (
        logged_in(trio[1].user).get(url).status_code == 404
    )  # artist of the same inquiry, not chosen
    assert Client().get(url).status_code == 302  # login
    assert logged_in(other_member.user).post(url, {"answer": "yes"}).status_code == 404
    assert logged_in(trio[1].user).post(url, {"answer": "yes"}).status_code == 404
    assert PerformanceAnswer.objects.count() == 0


def test_post_flow_and_csrf_free_second_answer_message(member, trio):  # noqa: F811
    inquiry, row = past_case(member, trio)
    url = reverse("inquiries:performance", args=[inquiry.pk])
    client = logged_in(member.user)
    assert client.post(url, {"answer": "maybe"}).status_code == 302
    assert PerformanceAnswer.objects.count() == 0
    assert client.post(url, {"answer": "yes"}).status_code == 302
    assert status(row) == RecipientStatus.PERFORMED
    again = client.post(url, {"answer": "no"}, follow=True)
    assert "odpowiedziałeś" in again.content.decode()
    assert status(row) == RecipientStatus.PERFORMED


def test_status_labels_on_the_pages(member, trio):  # noqa: F811
    inquiry, row = past_case(member, trio)
    lifecycle.answer_performance(member.user, inquiry.pk, True)
    sent = logged_in(member.user).get(reverse("inquiries:sent", args=[inquiry.pk]))
    assert "zrealizowane" in sent.content.decode()
    received = logged_in(row.artist.user).get(reverse("inquiries:received", args=[inquiry.pk]))
    assert "zrealizowane" in received.content.decode()
    assert b"institution-contact" in received.content
    inbox = logged_in(row.artist.user).get(reverse("inquiries:inbox"))
    assert "zrealizowane" in inbox.content.decode()
