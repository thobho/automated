"""Message threads (US-5.6): access per artist and institution, validation, the grouped e-mails of
D27 (one at once, one more at the end of the 15 minutes), previews and the views."""

import pytest
from django.contrib import admin
from django.urls import reverse
from django.utils import timezone

from apps.notifications.models import OutboxEmail
from apps.profiles import publication
from apps.profiles.tests.test_publication import make_ready
from apps.trust import services as trust

from .. import services
from ..models import Inquiry, InquiryRecipient, InquiryStatus, Message, Side
from .conftest import logged_in

pytestmark = pytest.mark.django_db

QUESTION = "Czy sala 10 × 8 m wystarczy?"


@pytest.fixture
def duo(artist, legal_documents):
    other = publication.publish(make_ready("drugi.artysta@example.invalid", "Teatr Drugi"))
    trust.record_acceptance(other.user, ["terms", "privacy"])
    trust.record_acceptance(artist.user, ["terms", "privacy"])
    return artist, other


@pytest.fixture
def case(member, duo):
    inquiry = Inquiry.objects.create(
        institution=member.institution,
        author=member.user,
        status=InquiryStatus.NEW,
        date_kind="flexible",
        place="Aula",
        children_count=20,
        sent_at=timezone.now(),
    )
    rows = [InquiryRecipient.objects.create(inquiry=inquiry, artist=a) for a in duo]
    OutboxEmail.objects.all().delete()
    return inquiry, rows


def mails():
    return OutboxEmail.objects.filter(kind="thread_message").order_by("pk")


def post(user, case_, idx, body, commits):
    inquiry, rows = case_
    with commits(execute=True):
        return services.post_message(user, inquiry.pk, rows[idx].pk, body)


# --- access ---------------------------------------------------------------------------------------


def test_institution_member_posts_and_both_sides_see_it(
    member, case, duo, django_capture_on_commit_callbacks
):
    inquiry, rows = case
    message = post(member.user, case, 0, f"  {QUESTION}  ", django_capture_on_commit_callbacks)
    assert message.side == Side.INSTITUTION and message.body == QUESTION
    for user in (member.user, duo[0].user):
        thread = services.thread_for(user, inquiry.pk, rows[0].pk)
        assert [m.body for m in thread.messages] == [QUESTION]
    assert services.thread_for(member.user, inquiry.pk, rows[0].pk).side == Side.INSTITUTION
    assert services.thread_for(duo[0].user, inquiry.pk, rows[0].pk).side == Side.ARTIST


def test_other_artist_of_the_inquiry_cannot_read_or_write(
    member, case, duo, django_capture_on_commit_callbacks
):
    inquiry, rows = case
    post(member.user, case, 0, QUESTION, django_capture_on_commit_callbacks)
    intruder = duo[1].user
    assert services.thread_for(intruder, inquiry.pk, rows[0].pk) is None
    assert post(intruder, case, 0, "Wchodzę", django_capture_on_commit_callbacks) is None
    assert Message.objects.count() == 1


def test_foreign_institution_anonymous_and_wrong_pair_get_nothing(
    member, other_member, case, django_capture_on_commit_callbacks
):
    from django.contrib.auth.models import AnonymousUser

    inquiry, rows = case
    assert services.thread_for(other_member.user, inquiry.pk, rows[0].pk) is None
    assert post(other_member.user, case, 0, "Hej", django_capture_on_commit_callbacks) is None
    assert services.thread_for(AnonymousUser(), inquiry.pk, rows[0].pk) is None
    assert services.thread_for(member.user, inquiry.pk + 1, rows[0].pk) is None
    assert Message.objects.count() == 0


def test_draft_inquiry_has_no_thread(member, case, django_capture_on_commit_callbacks):
    inquiry, rows = case
    Inquiry.objects.filter(pk=inquiry.pk).update(status=InquiryStatus.DRAFT)
    assert services.thread_for(member.user, inquiry.pk, rows[0].pk) is None
    assert post(member.user, case, 0, "Hej", django_capture_on_commit_callbacks) is None


def test_unconfirmed_member_cannot_post(member, case, django_capture_on_commit_callbacks):
    member.user.email_confirmed_at = None
    member.user.save()
    assert post(member.user, case, 0, "Hej", django_capture_on_commit_callbacks) is None


@pytest.mark.parametrize("body", ["", "   \n ", "x" * 1001])
def test_invalid_body_saves_and_queues_nothing(
    member, case, body, django_capture_on_commit_callbacks
):
    with pytest.raises(services.MessageInvalid) as caught:
        post(member.user, case, 0, body, django_capture_on_commit_callbacks)
    assert str(caught.value.message)
    assert Message.objects.count() == 0 and mails().count() == 0


def test_thousand_characters_are_fine(member, case, django_capture_on_commit_callbacks):
    assert post(member.user, case, 0, "x" * 1000, django_capture_on_commit_callbacks)


def test_messages_are_not_in_the_admin():
    assert Message not in admin.site._registry


# --- e-mails (D27) --------------------------------------------------------------------------------


def test_first_message_sends_one_email_with_preview_and_no_addresses(
    member, case, duo, django_capture_on_commit_callbacks
):
    inquiry, rows = case
    post(member.user, case, 0, QUESTION, django_capture_on_commit_callbacks)
    (mail,) = mails()
    assert mail.address == duo[0].user.email
    assert QUESTION in mail.body and member.institution.name in mail.body
    assert reverse("inquiries:thread", args=[inquiry.pk, rows[0].pk]) in mail.body
    for address in (member.user.email, duo[0].user.email):
        assert address not in mail.body and address not in mail.html_body


def test_preview_is_at_most_200_characters(member, case, django_capture_on_commit_callbacks):
    post(member.user, case, 0, "słowo " * 100, django_capture_on_commit_callbacks)
    (mail,) = mails()
    shown = [line for line in mail.body.splitlines() if line.startswith("słowo")]
    assert len(shown) == 1 and len(shown[0]) <= 200 and shown[0].endswith("…")


def test_grouping_three_messages_then_one_more_email(
    member, case, duo, clock, queue, django_capture_on_commit_callbacks
):
    inquiry, rows = case
    for text in ("Pierwsza", "Druga", "Trzecia"):
        post(member.user, case, 0, text, django_capture_on_commit_callbacks)
        clock.advance(minutes=2)
    assert mails().count() == 1  # the rest waits for the end of the window
    (job,) = [j for j in queue.jobs.values() if j["task_name"] == "inquiries.send_thread_digest"]
    first = Message.objects.order_by("pk").first()
    assert job["scheduled_at"] == first.created_at + services.THREAD_WINDOW

    args = job["args"]
    clock.advance(minutes=10)
    services.send_thread_digest(**args)
    services.send_thread_digest(**args)  # a retried or doubled job sends nothing twice
    assert mails().count() == 2
    digest = mails().last()
    assert "2" in digest.body and "Trzecia" in digest.body and "Druga" not in digest.body


def test_single_message_sends_no_second_email(member, case, django_capture_on_commit_callbacks):
    post(member.user, case, 0, "Jedna", django_capture_on_commit_callbacks)
    first = Message.objects.get()
    assert (
        services.send_thread_digest(first.recipient_id, first.recipient.artist.user_id, first.pk)
        is None
    )
    assert mails().count() == 1


def test_message_after_the_window_opens_a_new_one(
    member, case, clock, django_capture_on_commit_callbacks
):
    post(member.user, case, 0, "Pierwsza", django_capture_on_commit_callbacks)
    clock.advance(minutes=16)
    post(member.user, case, 0, "Po przerwie", django_capture_on_commit_callbacks)
    assert mails().count() == 2


def test_windows_are_per_thread(member, case, clock, django_capture_on_commit_callbacks):
    post(member.user, case, 0, "Do A", django_capture_on_commit_callbacks)
    post(member.user, case, 1, "Do B", django_capture_on_commit_callbacks)
    assert mails().count() == 2


def test_artist_reply_goes_to_the_author_and_names_the_artist(
    member, case, duo, django_capture_on_commit_callbacks
):
    post(member.user, case, 0, QUESTION, django_capture_on_commit_callbacks)
    post(duo[0].user, case, 0, "Tak, wystarczy.", django_capture_on_commit_callbacks)
    reply = mails().last()
    assert reply.address == member.user.email
    assert duo[0].name in reply.body and "Tak, wystarczy." in reply.body
    assert duo[0].user.email not in reply.body and member.user.email not in reply.body


def test_artist_reply_goes_to_every_member_when_the_author_is_gone(
    member, other_member, case, duo, django_capture_on_commit_callbacks
):
    inquiry, rows = case
    from apps.institutions.models import InstitutionMember

    InstitutionMember.objects.filter(pk=other_member.pk).update(institution=member.institution)
    Inquiry.objects.filter(pk=inquiry.pk).update(author=None)
    post(duo[0].user, case, 0, "Dzień dobry", django_capture_on_commit_callbacks)
    assert sorted(m.address for m in mails()) == sorted(
        [member.user.email, other_member.user.email]
    )


# --- views ----------------------------------------------------------------------------------------


def thread_url(case_, idx):
    inquiry, rows = case_
    return reverse("inquiries:thread", args=[inquiry.pk, rows[idx].pk])


def test_view_shows_messages_escaped_and_accepts_posts(member, case, duo):
    client = logged_in(member.user)
    response = client.post(thread_url(case, 0), {"body": "<script>alert(1)</script>"})
    assert response.status_code == 302
    page = client.get(thread_url(case, 0)).content.decode()
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page and "<script>alert" not in page
    assert "Placówka" in page


def test_view_invalid_body_shows_polish_error(member, case):
    client = logged_in(member.user)
    response = client.post(thread_url(case, 0), {"body": ""})
    assert response.status_code == 400
    assert "Napisz wiadomość." in response.content.decode()
    assert Message.objects.count() == 0


def test_view_404_for_other_artist_and_other_institution(member, other_member, case, duo):
    assert logged_in(duo[1].user).get(thread_url(case, 0)).status_code == 404
    assert logged_in(duo[1].user).post(thread_url(case, 0), {"body": "x"}).status_code == 404
    assert logged_in(other_member.user).get(thread_url(case, 0)).status_code == 404
    assert Message.objects.count() == 0


def test_pages_link_to_the_threads(member, case, duo):
    sent = logged_in(member.user).get(reverse("inquiries:sent", args=[case[0].pk])).content.decode()
    assert thread_url(case, 0) in sent and thread_url(case, 1) in sent
    received = (
        logged_in(duo[0].user)
        .get(reverse("inquiries:received", args=[case[0].pk]))
        .content.decode()
    )
    assert thread_url(case, 0) in received and thread_url(case, 1) not in received
