"""The "Sprawdź termin" and "Zapytaj o tę ofertę" links of the public page (US-3.5)."""

import re

import pytest
from django.test import Client
from django.urls import reverse

from apps.artists.models import Artist, Offer
from apps.profiles import previews, publication

from .test_publication import client_for, make_ready

pytestmark = pytest.mark.django_db

NOTE = "Przycisk zadziała po publikacji strony."


def published(email="termin@example.invalid") -> Artist:
    artist = make_ready(email)
    publication.publish(artist)
    return Artist.objects.get(pk=artist.pk)


def public_html(artist) -> str:
    response = Client().get(reverse("profiles:public", args=[artist.slug]))
    assert response.status_code == 200
    return response.content.decode()


def test_published_page_links_the_date_button_to_the_form():
    artist = published()
    html = public_html(artist)
    form = reverse("inquiries:new", args=[artist.slug])
    # the top button, the section button and the pinned phone button, all without an offer
    assert html.count(f'href="{form}"') == 3
    assert 'class="button" href="#inquiry"' not in html and NOTE not in html  # nav link stays
    assert "disabled" not in re.search(r'<section id="inquiry".*?</section>', html, re.S).group(0)


def test_each_published_offer_card_has_one_link_with_its_id():
    artist = published()
    form = reverse("inquiries:new", args=[artist.slug])
    Offer.objects.create(artist=artist, title="Dodana później", description="x", price_pln=1)
    html = public_html(artist)
    public = list(Offer.objects.filter(artist=artist).exclude(title="Dodana później"))
    assert public
    links = re.findall(rf'href="{re.escape(form)}\?oferta=(\d+)"', html)
    assert sorted(int(i) for i in links) == sorted(o.pk for o in public)
    assert html.count("Zapytaj o tę ofertę") == len(public)


def test_public_page_still_has_no_artist_email_or_phone():
    artist = published("kontakt-termin@example.invalid")
    html = public_html(artist)
    assert "mailto:" not in html and "tel:" not in html
    assert "kontakt-termin@example.invalid" not in html


def test_owner_preview_shows_a_disabled_button_and_the_note():
    artist = published("podglad-termin@example.invalid")
    html = client_for(artist).get(reverse("profiles:preview")).content.decode()
    assert NOTE in html
    assert '<button type="button" class="button" disabled' in html
    assert "/zapytania/nowe/" not in html and "oferta=" not in html


def test_private_preview_link_shows_a_disabled_button_and_the_note():
    artist = make_ready("szkic-termin@example.invalid")  # a draft: no public page yet
    _, token = previews.create_link(artist)
    response = Client().get(reverse("profiles:shared_preview", args=[token]))
    assert response.status_code == 200
    html = response.content.decode()
    assert NOTE in html and "oferta=" not in html
    # the top and pinned buttons only scroll to the note
    assert html.count('class="button" href="#inquiry"') == 2


def test_an_offer_renamed_or_deleted_after_publication_loses_its_link():
    artist = published("zmiana-termin@example.invalid")
    before = public_html(artist).count("oferta=")
    assert before >= 1
    Offer.objects.filter(artist=artist).update(title="Inny tytuł")  # not on the snapshot any more
    html = public_html(artist)
    assert "oferta=" not in html and "Zapytaj o tę ofertę" not in html
    assert html.count(f'href="{reverse("inquiries:new", args=[artist.slug])}"') == 3
