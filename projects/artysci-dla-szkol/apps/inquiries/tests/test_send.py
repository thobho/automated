"""Sending an inquiry to up to 3 artists (US-5.2, D19, D9): the service, the e-mails, the contact
reveal and who may see what."""

from urllib.parse import urlencode

import pytest
from django.urls import reverse

from apps.analytics.models import Event
from apps.notifications.models import OutboxEmail
from apps.profiles import publication
from apps.profiles.tests.test_publication import make_ready
from apps.trust import services as trust

from .. import services
from ..models import Inquiry, InquiryRecipient, InquiryStatus
from . import test_views as tv
from .conftest import logged_in

pytestmark = pytest.mark.django_db


@pytest.fixture
def artists(artist):
    """Three published artists (the `artist` fixture and two more)."""
    more = [
        publication.publish(make_ready(f"drugi{i}@example.invalid", f"Teatr Drugi {i}"))
        for i in (1, 2)
    ]
    return [artist, *more]


def many_url(chosen):
    return reverse("inquiries:new_many") + "?" + urlencode([("artysta", a.slug) for a in chosen])


def make_draft(member, chosen):
    client = logged_in(member.user)
    response = client.post(many_url(chosen), tv.post_data())
    assert response.status_code == 302, response.content.decode()[:500]
    return client, Inquiry.objects.latest("pk")


def test_ticked_artists_open_one_form_without_offer_field(member, artists):
    response = logged_in(member.user).get(many_url(artists[:2]))
    html = response.content.decode()
    assert response.status_code == 200
    assert artists[0].name in html and artists[1].name in html
    assert 'name="offer"' not in html


def test_draft_has_one_recipient_row_per_artist(member, artists):
    _, inquiry = make_draft(member, artists[:2])
    assert inquiry.status == InquiryStatus.DRAFT
    assert inquiry.recipients.count() == 2


@pytest.mark.parametrize("count", [0, 4])
def test_wrong_number_of_artists_is_refused(member, artists, count):
    chosen = (artists + [artists[0]])[:count]
    # 4 distinct artists need a fourth published one
    if count == 4:
        chosen = [*artists, publication.publish(make_ready("czwarty@example.invalid", "Czwarty"))]
    client = logged_in(member.user)
    response = client.get(many_url(chosen))
    assert response.status_code == 400
    assert "Nie można wysłać zapytania" in response.content.decode()
    response = client.post(many_url(chosen), tv.post_data())
    assert response.status_code == 400
    assert not Inquiry.objects.exists()


def test_same_artist_twice_is_refused(member, artists):
    response = logged_in(member.user).post(many_url([artists[0], artists[0]]), tv.post_data())
    assert response.status_code == 400
    assert "więcej niż raz" in response.content.decode()
    assert not Inquiry.objects.exists()


def test_unpublished_artist_is_refused_in_the_form(member, artists):
    publication.withdraw(artists[1])
    response = logged_in(member.user).get(many_url(artists[:2]))
    assert response.status_code == 400
    assert not Inquiry.objects.exists()


def test_send_to_two_artists(member, artists):
    client, inquiry = make_draft(member, artists[:2])
    response = client.post(reverse("inquiries:send", args=[inquiry.pk]))
    inquiry.refresh_from_db()
    assert response.status_code == 302
    assert response["Location"] == reverse("inquiries:sent", args=[inquiry.pk])
    assert inquiry.status == InquiryStatus.NEW and inquiry.sent_at is not None
    assert InquiryRecipient.objects.filter(inquiry=inquiry).count() == 2
    mails = OutboxEmail.objects.filter(kind="new_inquiry")
    assert mails.count() == 2
    assert {m.user_id for m in mails} == {a.user_id for a in artists[:2]}
    for mail in mails:
        assert "do których trafiło to samo zapytanie (łącznie z Tobą): 2" in mail.body
        # D132/T58: no notes, no data about the children
        assert "Aula na parterze" not in mail.body and "28" not in mail.body
        assert "Aula na parterze" not in mail.html_body
        assert reverse("inquiries:received", args=[inquiry.pk]) in mail.body


def test_repeated_send_sends_nothing_more(member, artists):
    client, inquiry = make_draft(member, artists[:2])
    send_url = reverse("inquiries:send", args=[inquiry.pk])
    assert client.post(send_url).status_code == 302
    assert client.post(send_url).status_code == 302
    assert OutboxEmail.objects.filter(kind="new_inquiry").count() == 2
    assert Event.objects.filter(name="inquiry_sent").count() == 1
    assert services.send(member.user, inquiry.pk).status == InquiryStatus.NEW
    assert OutboxEmail.objects.filter(kind="new_inquiry").count() == 2


def test_withdrawn_artist_refuses_the_whole_send(member, artists):
    client, inquiry = make_draft(member, artists[:2])
    publication.withdraw(artists[1])
    response = client.post(reverse("inquiries:send", args=[inquiry.pk]))
    inquiry.refresh_from_db()
    assert response.status_code == 400
    assert artists[1].name in response.content.decode()
    assert inquiry.status == InquiryStatus.DRAFT and inquiry.sent_at is None
    assert not OutboxEmail.objects.filter(kind="new_inquiry").exists()
    assert not Event.objects.filter(name="inquiry_sent").exists()


def test_failure_inside_send_rolls_everything_back(member, artists, monkeypatch):
    _, inquiry = make_draft(member, artists[:2])
    calls = []

    def boom(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("second e-mail fails")

    monkeypatch.setattr(services, "notify", boom)
    with pytest.raises(RuntimeError):
        services.send(member.user, inquiry.pk)
    inquiry.refresh_from_db()
    assert inquiry.status == InquiryStatus.DRAFT


def test_past_date_is_refused_at_send(member, artists, clock):
    _, inquiry = make_draft(member, artists[:1])
    Inquiry.objects.filter(pk=inquiry.pk).update(date_from="2020-01-01")
    with pytest.raises(services.SendRefused):
        services.send(member.user, inquiry.pk)


def test_foreign_institution_cannot_send(member, other_member, artists):
    _, inquiry = make_draft(member, artists[:1])
    client = logged_in(other_member.user)
    assert client.post(reverse("inquiries:send", args=[inquiry.pk])).status_code == 404
    assert Inquiry.objects.get().status == InquiryStatus.DRAFT


def test_analytics_event_has_only_ids_and_a_count(member, artists):
    client, inquiry = make_draft(member, artists)
    client.post(reverse("inquiries:send", args=[inquiry.pk]))
    event = Event.objects.get(name="inquiry_sent")
    assert event.properties == {"inquiry_id": inquiry.pk, "artist_count": 3}
    assert "@" not in str(event.properties) and artists[0].name not in str(event.properties)


# --- the contact reveal (D9) ----------------------------------------------------------


def sent_inquiry(member, chosen):
    client, inquiry = make_draft(member, chosen)
    client.post(reverse("inquiries:send", args=[inquiry.pk]))
    return client, inquiry


def test_confirmation_page_shows_each_contact(member, artists):
    client, inquiry = sent_inquiry(member, artists[:2])
    html = client.get(reverse("inquiries:sent", args=[inquiry.pk])).content.decode()
    for artist in artists[:2]:
        assert artist.user.email in html and artist.name in html
        assert reverse("profiles:public", args=[artist.slug]) in html
    assert artists[2].user.email not in html


def test_confirmation_page_is_404_for_everyone_else(member, other_member, artists, client):
    _, inquiry = sent_inquiry(member, artists[:2])
    path = reverse("inquiries:sent", args=[inquiry.pk])
    for who in (logged_in(other_member.user), logged_in(artists[2].user), client):
        response = who.get(path)
        assert response.status_code in (404, 302)  # visitor goes to login
        assert artists[0].user.email not in response.content.decode()
    # An artist who is on the inquiry is still not the institution: 404, not the contacts.
    response = logged_in(artists[0].user).get(path)
    assert response.status_code == 404 or artists[1].user.email not in response.content.decode()


def test_draft_has_no_confirmation_page(member, artists):
    client, inquiry = make_draft(member, artists[:1])
    assert client.get(reverse("inquiries:sent", args=[inquiry.pk])).status_code == 404


def test_no_artist_email_in_catalog_or_public_page_before_or_after(member, artists, client):
    def pages():
        for path in (
            reverse("catalog:list"),
            *[reverse("profiles:public", args=[a.slug]) for a in artists],
        ):
            html = logged_in(member.user).get(path).content.decode()
            html += client.get(path).content.decode()
            yield html

    emails = [a.user.email for a in artists]
    assert not [e for html in pages() for e in emails if e in html]
    sent_inquiry(member, artists[:2])
    assert not [e for html in pages() for e in emails if e in html]


def accepted(artists):
    for artist in artists:
        trust.record_acceptance(artist.user, ["terms", "privacy"])


def test_recipient_sees_the_inquiry_with_answer_forms_others_get_404(member, artists):
    accepted(artists)
    _, inquiry = sent_inquiry(member, artists[:2])
    path = reverse("inquiries:received", args=[inquiry.pk])
    response = logged_in(artists[0].user).get(path)
    html = response.content.decode()
    assert response.status_code == 200
    assert "2 artystów (w tym Ty)" in html and "Aula na parterze" in html
    # US-5.4: the only forms are the two answers (offer, decline)
    assert 'id="offer-form"' in html and 'id="decline-form"' in html
    assert logged_in(artists[2].user).get(path).status_code == 404


def test_draft_is_not_visible_to_recipient(member, artists):
    accepted(artists)
    _, inquiry = make_draft(member, artists[:1])
    path = reverse("inquiries:received", args=[inquiry.pk])
    assert logged_in(artists[0].user).get(path).status_code == 404
