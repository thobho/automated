"""`?oferta=<id>` from the public page's offer cards preselects the offer (US-3.5)."""

import re

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts import services as accounts
from apps.artists.models import Artist, Offer
from apps.inquiries import services
from apps.inquiries.models import Inquiry
from apps.profiles import publication
from apps.profiles.tests.test_publication import make_ready

from .test_views import post_data, url

pytestmark = pytest.mark.django_db


def selected(html) -> list[str]:
    """Values of the selected options of the offer select."""
    select = re.search(r'<select name="offer".*?</select>', html, re.S).group(0)
    return re.findall(r'<option value="([^"]*)"[^>]*\bselected\b', select)


def open_form(client, artist, oferta):
    response = client.get(url(artist), {"oferta": oferta})
    assert response.status_code == 200
    return response.content.decode()


@pytest.fixture
def foreign_offer(legal_documents):
    other = publication.publish(make_ready("inny-teatr@example.invalid", "Teatr Inny"))
    return Offer.objects.filter(artist=other).first()


# --- service -------------------------------------------------------------------------------------


def test_preselected_offer_accepts_only_a_published_offer_of_this_artist(
    artist, public_offer, unpublished_offer, foreign_offer
):
    assert services.preselected_offer(artist, str(public_offer.pk)) == public_offer.pk
    for raw in (
        None,
        "",
        str(unpublished_offer.pk),
        str(foreign_offer.pk),
        "999999",
        "abc",
        "-1",
        "1.0",
        " 1",
        "²",  # a Unicode digit that int() would refuse
        "9" * 40,
    ):
        assert services.preselected_offer(artist, raw) is None, raw


# --- view ----------------------------------------------------------------------------------------


def test_offer_link_opens_the_form_with_the_offer_selected(artist, public_offer):
    html = open_form(Client(), artist, public_offer.pk)
    assert selected(html) == [str(public_offer.pk)]


def test_logged_in_member_gets_the_offer_and_the_default_place(artist, member, public_offer):
    from .conftest import logged_in

    html = open_form(logged_in(member.user), artist, public_offer.pk)
    assert selected(html) == [str(public_offer.pk)]
    assert member.institution.name in html


def test_without_a_parameter_no_offer_is_selected(artist):
    response = Client().get(url(artist))
    assert response.status_code == 200
    assert selected(response.content.decode()) in ([], [""])


@pytest.mark.parametrize("case", ["foreign", "unpublished", "unknown", "text", "empty"])
def test_a_bad_parameter_is_ignored(artist, unpublished_offer, foreign_offer, case):
    oferta = {
        "foreign": foreign_offer.pk,
        "unpublished": unpublished_offer.pk,
        "unknown": 999999,
        "text": "trzy",
        "empty": "",
    }[case]
    assert selected(open_form(Client(), artist, oferta)) in ([], [""])


def test_the_session_stash_wins_over_the_parameter(artist, public_offer):
    other = Offer.objects.filter(artist=artist).exclude(pk=public_offer.pk).first()
    client = Client()
    client.post(url(artist), post_data(offer=""))  # stashed without an offer
    assert selected(open_form(client, artist, public_offer.pk)) in ([], [""])
    if other is not None:  # and a stashed offer is not replaced by the link's
        client.post(url(artist), post_data(offer=str(other.pk)))
        assert selected(open_form(client, artist, public_offer.pk)) == [str(other.pk)]


def test_anonymous_visitor_from_an_offer_link_keeps_every_value_after_login(
    artist, member, public_offer
):
    client = Client()
    entry = f"{url(artist)}?oferta={public_offer.pk}"
    assert selected(client.get(entry).content.decode()) == [str(public_offer.pk)]
    response = client.post(url(artist), post_data(offer=str(public_offer.pk)))
    assert response.status_code == 302 and response["Location"].startswith("/logowanie/")
    assert Inquiry.objects.count() == 0

    # the e-mailed link brings them back to the form they came from, offer link included
    _, token, _ = accounts.create_challenge(member.user)
    login = client.post(reverse("accounts:login_link"), {"t": token, "next": entry})
    assert login.status_code == 302 and login["Location"] == entry
    html = client.get(entry).content.decode()
    for typed in ("Szkoła Rola, Wrocław", "28", "2a, 2b", "Aula na parterze, brak sceny", "900"):
        assert typed in html
    assert selected(html) == [str(public_offer.pk)]

    saved = client.post(url(artist), post_data(offer=str(public_offer.pk)))
    assert saved.status_code == 302
    assert Inquiry.objects.get().offer_id == public_offer.pk


def test_unpublished_artist_with_an_offer_parameter_is_still_404(artist, public_offer):
    Artist.objects.filter(pk=artist.pk).update(publication_status="draft")
    assert Client().get(url(artist), {"oferta": public_offer.pk}).status_code == 404
