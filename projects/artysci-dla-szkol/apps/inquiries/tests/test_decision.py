"""The institution's decision (US-5.5, D20): accept one offer as a preliminary reservation or
reject one; status changes of all recipients, e-mails, contact visibility, analytics, views."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.analytics.models import Event
from apps.notifications.models import OutboxEmail
from apps.profiles import publication
from apps.profiles.tests.test_publication import make_ready
from apps.trust import services as trust

from .. import services
from ..models import (
    BillingForm,
    DeclineReason,
    Inquiry,
    InquiryRecipient,
    InquiryStatus,
    RecipientDecline,
    RecipientOffer,
    RecipientStatus,
)
from .conftest import logged_in

pytestmark = pytest.mark.django_db

SECRET_NOTE = "Tajna notatka o dzieciach"


@pytest.fixture
def trio(artist, legal_documents):
    """Three published artists: A and B send offers, C declines."""
    more = [
        publication.publish(make_ready(f"trzeci{i}@example.invalid", f"Teatr Trzeci {i}"))
        for i in (1, 2)
    ]
    chosen = [artist, *more]
    for a in chosen:
        trust.record_acceptance(a.user, ["terms", "privacy"])
    return chosen


def make_case(member, trio, *, valid_days=14):
    inquiry = Inquiry.objects.create(
        institution=member.institution,
        author=member.user,
        status=InquiryStatus.NEW,
        date_kind="flexible",
        place="Aula na parterze",
        children_count=25,
        sent_at=timezone.now(),
        notes=SECRET_NOTE,
    )
    rows = [InquiryRecipient.objects.create(inquiry=inquiry, artist=a) for a in trio]
    today = timezone.localdate()
    for row, price in zip(rows[:2], ("1200.00", "900.00"), strict=True):
        RecipientOffer.objects.create(
            recipient=row,
            price_pln=Decimal(price),
            billing_form=BillingForm.VAT_INVOICE,
            includes=f"Występ za {price}",
            valid_until=today + timedelta(days=valid_days),
        )
        row.status = RecipientStatus.OFFER_SENT
        row.save()
    RecipientDecline.objects.create(recipient=rows[2], reason=DeclineReason.BUSY)
    rows[2].status = RecipientStatus.DECLINED
    rows[2].save()
    OutboxEmail.objects.all().delete()  # drop the publication e-mails of the fixtures
    return inquiry, rows


def statuses(rows):
    return [InquiryRecipient.objects.get(pk=r.pk).status for r in rows]


def mails(kind):
    return OutboxEmail.objects.filter(kind=kind)


# --- accept ---------------------------------------------------------------------------------------


def test_accept_sets_all_statuses_and_sends_the_emails(member, trio):
    inquiry, rows = make_case(member, trio)
    a, b, c = rows
    assert services.accept_offer(member.user, inquiry.pk, a.pk) == a
    assert statuses(rows) == ["accepted", "rejected", "declined"]
    inquiry.refresh_from_db()
    assert inquiry.status == InquiryStatus.ACCEPTED

    accepted = list(mails("offer_accepted"))
    assert sorted(m.address for m in accepted) == sorted([trio[0].user.email, member.user.email])
    for m in accepted:
        assert "1200,00" in m.body and "Aula na parterze" in m.body and "25" in m.body
        assert SECRET_NOTE not in m.body and SECRET_NOTE not in m.html_body
    to_artist = next(m for m in accepted if m.address == trio[0].user.email)
    to_school = next(m for m in accepted if m.address == member.user.email)
    assert member.user.email in to_artist.body and member.institution.name in to_artist.body
    assert trio[0].user.email in to_school.body

    chosen = list(mails("other_artist_chosen"))
    assert [m.address for m in chosen] == [trio[1].user.email]
    assert trio[0].name not in chosen[0].body and "1200" not in chosen[0].body
    assert trio[0].user.email not in chosen[0].body


def test_unanswered_recipient_is_rejected_and_told(member, trio):
    inquiry, rows = make_case(member, trio)
    extra = publication.publish(make_ready("czwarty@example.invalid", "Teatr Czwarty"))
    new_row = InquiryRecipient.objects.create(inquiry=inquiry, artist=extra)
    services.accept_offer(member.user, inquiry.pk, rows[0].pk)
    assert InquiryRecipient.objects.get(pk=new_row.pk).status == RecipientStatus.REJECTED
    assert mails("other_artist_chosen").count() == 2


def test_second_accept_is_refused_and_changes_nothing(member, trio):
    inquiry, rows = make_case(member, trio)
    services.accept_offer(member.user, inquiry.pk, rows[0].pk)
    before = OutboxEmail.objects.count()
    for target in (rows[0], rows[1]):
        with pytest.raises(services.DecisionRefused):
            services.accept_offer(member.user, inquiry.pk, target.pk)
    assert statuses(rows) == ["accepted", "rejected", "declined"]
    assert OutboxEmail.objects.count() == before


def test_expired_offer_is_refused(member, trio):
    inquiry, rows = make_case(member, trio)
    RecipientOffer.objects.filter(recipient=rows[0]).update(
        valid_until=timezone.localdate() - timedelta(days=1)
    )
    with pytest.raises(services.DecisionRefused) as refused:
        services.accept_offer(member.user, inquiry.pk, rows[0].pk)
    assert "wygasła" in str(refused.value.message)
    assert statuses(rows) == ["offer_sent", "offer_sent", "declined"]
    assert OutboxEmail.objects.count() == 0


def test_offer_valid_until_today_can_be_accepted(member, trio):
    inquiry, rows = make_case(member, trio, valid_days=0)
    assert services.accept_offer(member.user, inquiry.pk, rows[0].pk) is not None


def test_cannot_accept_a_declined_or_foreign_row(member, other_member, trio):
    inquiry, rows = make_case(member, trio)
    with pytest.raises(services.DecisionRefused):
        services.accept_offer(member.user, inquiry.pk, rows[2].pk)
    assert services.accept_offer(other_member.user, inquiry.pk, rows[0].pk) is None
    assert services.accept_offer(member.user, inquiry.pk, 999999) is None
    assert services.accept_offer(trio[0].user, inquiry.pk, rows[0].pk) is None
    assert statuses(rows) == ["offer_sent", "offer_sent", "declined"]


def test_author_gone_every_member_gets_the_email(member, trio):
    inquiry, rows = make_case(member, trio)
    Inquiry.objects.filter(pk=inquiry.pk).update(author=None)
    services.accept_offer(member.user, inquiry.pk, rows[0].pk)
    assert [m.address for m in mails("offer_accepted") if m.address != trio[0].user.email] == [
        member.user.email
    ]


def test_accept_records_one_event_without_personal_data(member, trio):
    inquiry, rows = make_case(member, trio)
    services.accept_offer(member.user, inquiry.pk, rows[0].pk)
    events = Event.objects.filter(name="offer_accepted")
    assert events.count() == 1
    assert set(events[0].properties) == {"inquiry_id", "response_hours"}
    assert "1200" not in str(events[0].properties)


# --- reject ---------------------------------------------------------------------------------------


def test_reject_changes_only_that_recipient_and_sends_nothing(member, trio):
    inquiry, rows = make_case(member, trio)
    services.reject_offer(member.user, inquiry.pk, rows[1].pk)
    assert statuses(rows) == ["offer_sent", "rejected", "declined"]
    inquiry.refresh_from_db()
    assert inquiry.status == InquiryStatus.NEW
    assert OutboxEmail.objects.count() == 0
    assert Event.objects.filter(name="offer_rejected").count() == 1
    with pytest.raises(services.DecisionRefused):
        services.reject_offer(member.user, inquiry.pk, rows[1].pk)


def test_reject_by_foreign_member_is_404(other_member, member, trio):
    inquiry, rows = make_case(member, trio)
    assert services.reject_offer(other_member.user, inquiry.pk, rows[0].pk) is None
    assert statuses(rows)[0] == "offer_sent"


# --- views ----------------------------------------------------------------------------------------


def test_sent_page_compares_offers_and_lists_the_decline(member, trio):
    inquiry, rows = make_case(member, trio)
    page = logged_in(member.user).get(reverse("inquiries:sent", args=[inquiry.pk]))
    html = page.content.decode()
    assert page.status_code == 200
    assert 'id="compare"' in html and 'scope="col"' in html and 'scope="row"' in html
    assert "1200,00" in html or "1200.00" in html
    assert "termin zajęty" in html
    assert html.count("Akceptuj ofertę") == 2
    assert trio[2].name in html


def test_accept_get_shows_the_d20_note_and_post_confirms(member, trio):
    inquiry, rows = make_case(member, trio)
    client = logged_in(member.user)
    url = reverse("inquiries:accept", args=[inquiry.pk, rows[0].pk])
    page = client.get(url)
    assert "wstępna rezerwacja" in page.content.decode().lower()
    assert statuses(rows)[0] == "offer_sent"  # GET changes nothing
    done = client.post(url)
    assert done.status_code == 302
    assert statuses(rows) == ["accepted", "rejected", "declined"]
    again = client.post(url, follow=True)
    assert "zaakceptowaną ofertę" in again.content.decode()
    assert mails("offer_accepted").count() == 2


def test_accept_without_csrf_token_is_refused(member, trio):
    from django.test import Client

    inquiry, rows = make_case(member, trio)
    client = Client(enforce_csrf_checks=True)
    client.force_login(member.user)
    response = client.post(reverse("inquiries:accept", args=[inquiry.pk, rows[0].pk]))
    assert response.status_code == 403
    assert statuses(rows)[0] == "offer_sent"


def test_reject_view_and_artist_inbox_status(member, trio):
    inquiry, rows = make_case(member, trio)
    logged_in(member.user).post(reverse("inquiries:reject", args=[inquiry.pk, rows[1].pk]))
    inbox = logged_in(trio[1].user).get(reverse("inquiries:inbox"))
    assert "odrzucone przez placówkę" in inbox.content.decode()


def test_contact_only_for_the_accepted_artist(member, trio):
    inquiry, rows = make_case(member, trio)
    services.accept_offer(member.user, inquiry.pk, rows[0].pk)
    url = reverse("inquiries:received", args=[inquiry.pk])
    accepted_html = logged_in(trio[0].user).get(url).content.decode()
    assert member.user.email in accepted_html and 'id="institution-contact"' in accepted_html
    for other in (trio[1], trio[2]):
        html = logged_in(other.user).get(url).content.decode()
        assert member.user.email not in html and "institution-contact" not in html


def test_artist_cannot_post_decisions(member, trio):
    inquiry, rows = make_case(member, trio)
    for name in ("accept", "reject"):
        response = logged_in(trio[0].user).post(
            reverse(f"inquiries:{name}", args=[inquiry.pk, rows[0].pk])
        )
        assert response.status_code == 403
    assert statuses(rows)[0] == "offer_sent"
