"""The artist's answer to an inquiry (US-5.4, D21): offer with a gross price, or a decline with a
reason; status guard, validation, idempotency, e-mail, analytics, who may see what."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction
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


@pytest.fixture
def artists(artist):
    more = [
        publication.publish(make_ready(f"drugi{i}@example.invalid", f"Teatr Drugi {i}"))
        for i in (1, 2)
    ]
    chosen = [artist, *more]
    for a in chosen:
        trust.record_acceptance(a.user, ["terms", "privacy"])
    return chosen


def make_inquiry(member, chosen, *, hours_ago=5, **over):
    sent_at = timezone.now() - timedelta(hours=hours_ago)
    inquiry = Inquiry.objects.create(
        institution=member.institution,
        author=member.user,
        status=InquiryStatus.NEW,
        date_kind="flexible",
        place="Aula na parterze",
        children_count=25,
        sent_at=sent_at,
        notes="Tajna notatka o dzieciach",
        **over,
    )
    for a in chosen:
        InquiryRecipient.objects.create(inquiry=inquiry, artist=a)
    return inquiry


def offer_values(**over):
    soon = timezone.localdate() + timedelta(days=30)
    values = {
        "price_pln": Decimal("1200.00"),
        "billing_form": BillingForm.VAT_INVOICE,
        "includes": "Występ 45 minut i warsztat",
        "conditions": "Dojazd po stronie artysty",
        "proposed_date": soon,
        "valid_until": timezone.localdate() + timedelta(days=14),
    }
    return {**values, **over}


def offer_post(**over):
    values = offer_values(**over)
    return {f"offer-{k}": ("" if v is None else v) for k, v in values.items()}


def row_of(inquiry, artist):
    return InquiryRecipient.objects.get(inquiry=inquiry, artist=artist)


def mails():
    return OutboxEmail.objects.filter(kind="offer_received")


# --- services ------------------------------------------------------------------------------------


def test_offer_is_stored_status_changes_one_email_and_event(member, artists):
    inquiry = make_inquiry(member, artists[:2], hours_ago=5)
    recipient = services.send_offer(artists[0].user, inquiry.pk, offer_values())
    assert recipient.status == RecipientStatus.OFFER_SENT
    offer = RecipientOffer.objects.get(recipient=recipient)
    assert offer.price_pln == Decimal("1200.00") and offer.billing_form == "vat_invoice"
    assert offer.valid_until == timezone.localdate() + timedelta(days=14)
    assert row_of(inquiry, artists[1]).status == RecipientStatus.NEW  # the other is untouched
    [mail] = mails()
    assert mail.user_id == member.user.pk
    assert artists[0].name in mail.body and "1200,00" in mail.body and "faktura VAT" in mail.body
    assert "Tajna notatka" not in mail.body and "Występ 45 minut" not in mail.body
    assert f"/zapytania/{inquiry.pk}/wyslane/" in mail.body
    [event] = Event.objects.filter(name="offer_sent")
    assert event.properties["inquiry_id"] == inquiry.pk
    assert 4.9 <= event.properties["response_hours"] <= 5.2
    assert "1200" not in str(event.properties) and artists[0].name not in str(event.properties)


def test_default_valid_until_is_14_days_from_today():
    assert services.default_valid_until() == timezone.localdate() + timedelta(days=14)


def test_decline_stores_reason_and_emails_the_reason(member, artists):
    inquiry = make_inquiry(member, artists[:1])
    values = {"reason": DeclineReason.OUT_OF_AREA, "comment": "Za daleko, przepraszam"}
    recipient = services.decline(artists[0].user, inquiry.pk, values)
    assert recipient.status == RecipientStatus.DECLINED
    answer = RecipientDecline.objects.get(recipient=recipient)
    assert answer.reason == "out_of_area" and answer.comment == "Za daleko, przepraszam"
    [mail] = mails()
    assert "poza obszarem" in mail.body and "odmówił" in mail.body
    assert "Za daleko" not in mail.body  # the free-text comment stays in the service (T58)
    [event] = Event.objects.filter(name="inquiry_declined")
    assert event.properties == {"inquiry_id": inquiry.pk, "reason": "out_of_area"}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("price_pln", Decimal("0")),
        ("price_pln", Decimal("-5")),
        ("price_pln", None),
        ("price_pln", Decimal("10.001")),
        ("billing_form", "gotowka"),
        ("includes", "  "),
        ("proposed_date", timezone.localdate() - timedelta(days=1)),
        ("valid_until", timezone.localdate() - timedelta(days=1)),
        ("valid_until", None),
    ],
)
def test_each_offer_rule_refuses_and_stores_nothing(member, artists, field, value):
    inquiry = make_inquiry(member, artists[:1])
    with pytest.raises(services.AnswerInvalid) as raised:
        services.send_offer(artists[0].user, inquiry.pk, offer_values(**{field: value}))
    assert field in raised.value.errors
    assert not RecipientOffer.objects.exists() and not mails().exists()
    assert not Event.objects.filter(name="offer_sent").exists()
    assert row_of(inquiry, artists[0]).status == RecipientStatus.NEW


def test_today_is_a_valid_date_and_proposed_date_is_optional(member, artists):
    inquiry = make_inquiry(member, artists[:1])
    today = timezone.localdate()
    services.send_offer(
        artists[0].user, inquiry.pk, offer_values(proposed_date=None, valid_until=today)
    )
    assert RecipientOffer.objects.get().proposed_date is None


def test_decline_needs_a_known_reason(member, artists):
    inquiry = make_inquiry(member, artists[:1])
    with pytest.raises(services.AnswerInvalid):
        services.decline(artists[0].user, inquiry.pk, {"reason": "bo tak", "comment": ""})
    assert not RecipientDecline.objects.exists()


@pytest.mark.parametrize("first", ["offer", "decline"])
@pytest.mark.parametrize("second", ["offer", "decline"])
def test_answered_recipient_refuses_any_second_answer(member, artists, first, second):
    inquiry = make_inquiry(member, artists[:1])
    user = artists[0].user
    calls = {
        "offer": lambda: services.send_offer(user, inquiry.pk, offer_values()),
        "decline": lambda: services.decline(user, inquiry.pk, {"reason": "busy", "comment": ""}),
    }
    calls[first]()
    with pytest.raises(services.AnswerRefused) as raised:
        calls[second]()
    assert "już odpowiedziałeś" in str(raised.value.message)
    assert mails().count() == 1
    assert RecipientOffer.objects.count() + RecipientDecline.objects.count() == 1
    assert Event.objects.filter(name__in=["offer_sent", "inquiry_declined"]).count() == 1


def test_other_artist_and_drafts_are_not_found(member, artists):
    inquiry = make_inquiry(member, artists[:1])
    assert services.send_offer(artists[1].user, inquiry.pk, offer_values()) is None
    assert services.decline(artists[1].user, inquiry.pk, {"reason": "busy"}) is None
    inquiry.status = InquiryStatus.DRAFT
    inquiry.save()
    assert services.send_offer(artists[0].user, inquiry.pk, offer_values()) is None
    assert not RecipientOffer.objects.exists() and not mails().exists()


def test_failure_after_the_row_is_written_rolls_everything_back(member, artists, monkeypatch):
    inquiry = make_inquiry(member, artists[:1])

    def boom(*args, **kwargs):
        raise RuntimeError("e-mail broke")

    monkeypatch.setattr(services, "notify", boom)
    with pytest.raises(RuntimeError):
        services.send_offer(artists[0].user, inquiry.pk, offer_values())
    assert not RecipientOffer.objects.exists()
    assert row_of(inquiry, artists[0]).status == RecipientStatus.NEW


def test_author_gone_the_whole_institution_is_told(member, artists):
    from apps.accounts.tests.conftest import make_institution_member

    colleague = make_institution_member("kolega@example.invalid")
    colleague.institution_member.institution = member.institution
    colleague.institution_member.save()
    inquiry = make_inquiry(member, artists[:1])
    Inquiry.objects.filter(pk=inquiry.pk).update(author=None)
    services.send_offer(artists[0].user, inquiry.pk, offer_values())
    assert {m.user_id for m in mails()} == {member.user.pk, colleague.pk}


def test_price_constraint_is_in_the_database(member, artists):
    inquiry = make_inquiry(member, artists[:1])
    with pytest.raises(IntegrityError), transaction.atomic():
        RecipientOffer.objects.create(
            recipient=row_of(inquiry, artists[0]),
            price_pln=Decimal("0"),
            billing_form="bill",
            includes="x",
            valid_until=timezone.localdate(),
        )


@pytest.mark.parametrize(
    ("declared", "expected"),
    [("rachunek", "bill"), ("faktura", "vat_invoice"), (None, "")],
)
def test_billing_form_is_prefilled_from_the_statement(artists, declared, expected):
    artist = artists[0]
    if declared:
        if trust.current(trust.Kind.BILLING_FORM) is None:
            trust.publish(trust.Kind.BILLING_FORM, "Treść oświadczenia", False)
        trust.make_statement(artist, trust.Kind.BILLING_FORM, billing_form=declared)
    assert services.default_billing_form(artist) == expected


# --- views ---------------------------------------------------------------------------------------


def url(name, inquiry):
    return reverse(f"inquiries:{name}", args=[inquiry.pk])


def test_form_shows_both_forms_with_defaults_and_prefilled_billing_form(member, artists):
    trust.publish(trust.Kind.BILLING_FORM, "Treść oświadczenia", False)
    trust.make_statement(artists[0], trust.Kind.BILLING_FORM, billing_form="rachunek")
    inquiry = make_inquiry(member, artists[:1])
    html = logged_in(artists[0].user).get(url("received", inquiry)).content.decode()
    valid = (timezone.localdate() + timedelta(days=14)).isoformat()
    assert 'id="offer-form"' in html and 'id="decline-form"' in html
    assert f'value="{valid}"' in html
    checked = html.split('value="bill"')[1].split(">")[0]
    assert "checked" in checked


def test_offer_post_redirects_and_the_detail_shows_it_read_only(member, artists):
    inquiry = make_inquiry(member, artists[:1])
    client = logged_in(artists[0].user)
    response = client.post(url("offer", inquiry), offer_post(price_pln="1 200,50"))
    assert response.status_code == 302
    html = client.get(url("received", inquiry)).content.decode()
    assert "oferta wysłana" in html and "1200,50 zł" in html.replace(".", ",")
    assert 'id="offer-form"' not in html and 'id="my-answer"' in html


def test_invalid_offer_shows_polish_errors_and_saves_nothing(member, artists):
    inquiry = make_inquiry(member, artists[:1])
    past = (timezone.localdate() - timedelta(days=2)).isoformat()
    response = logged_in(artists[0].user).post(
        url("offer", inquiry),
        offer_post(price_pln="0", proposed_date=past, valid_until=past),
    )
    html = response.content.decode()
    assert response.status_code == 400
    assert "Cena brutto musi być większa od zera." in html
    assert "Proponowany termin nie może być z przeszłości." in html
    assert "Data ważności nie może być z przeszłości." in html
    assert not RecipientOffer.objects.exists() and not mails().exists()


def test_garbage_price_text_is_a_field_error_not_a_crash(member, artists):
    inquiry = make_inquiry(member, artists[:1])
    response = logged_in(artists[0].user).post(url("offer", inquiry), offer_post(price_pln="NaN"))
    assert response.status_code == 400
    assert not RecipientOffer.objects.exists()


def test_repeated_post_changes_nothing_and_says_so(member, artists):
    inquiry = make_inquiry(member, artists[:1])
    client = logged_in(artists[0].user)
    client.post(url("offer", inquiry), offer_post())
    again = client.post(url("offer", inquiry), offer_post(price_pln="9999"), follow=True)
    assert "już odpowiedziałeś" in again.content.decode()
    assert RecipientOffer.objects.get().price_pln == Decimal("1200.00")
    assert mails().count() == 1
    other = client.post(url("decline", inquiry), {"decline-reason": "busy"}, follow=True)
    assert "już odpowiedziałeś" in other.content.decode()
    assert not RecipientDecline.objects.exists() and mails().count() == 1


def test_decline_post_and_invalid_reason(member, artists):
    inquiry = make_inquiry(member, artists[:1])
    client = logged_in(artists[0].user)
    bad = client.post(url("decline", inquiry), {"decline-reason": ""})
    assert bad.status_code == 400 and "Wybierz powód odmowy." in bad.content.decode()
    ok = client.post(
        url("decline", inquiry), {"decline-reason": "other", "decline-comment": "Choroba"}
    )
    assert ok.status_code == 302
    html = client.get(url("received", inquiry)).content.decode()
    assert "odrzucone przez artystę" in html and "Choroba" in html


def test_another_artist_and_institution_cannot_answer(member, artists):
    inquiry = make_inquiry(member, artists[:1])
    assert logged_in(artists[1].user).post(url("offer", inquiry), offer_post()).status_code == 404
    assert (
        logged_in(artists[1].user)
        .post(url("decline", inquiry), {"decline-reason": "busy"})
        .status_code
        == 404
    )
    assert logged_in(member.user).post(url("offer", inquiry), offer_post()).status_code == 403
    assert not RecipientOffer.objects.exists() and not mails().exists()


def test_institution_page_shows_both_answers_others_get_404(member, other_member, artists):
    inquiry = make_inquiry(member, artists[:2])
    logged_in(artists[0].user).post(url("offer", inquiry), offer_post())
    logged_in(artists[1].user).post(
        url("decline", inquiry), {"decline-reason": "busy", "decline-comment": "Koncert"}
    )
    html = logged_in(member.user).get(url("sent", inquiry)).content.decode()
    assert "1200,00 zł" in html.replace(".", ",") and "faktura VAT" in html
    assert "Występ 45 minut i warsztat" in html and "Dojazd po stronie artysty" in html
    assert "termin zajęty" in html and "Koncert" in html
    assert "oferta wysłana" in html and "odrzucone przez artystę" in html
    assert logged_in(other_member.user).get(url("sent", inquiry)).status_code == 404
