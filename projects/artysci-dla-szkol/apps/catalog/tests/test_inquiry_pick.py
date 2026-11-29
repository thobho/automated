"""The "Zapytaj" checkboxes and the bar on the catalog (US-5.2, D19): only for institution users,
the choice lives in the URL, a 4th box is disabled, and the server caps what it echoes."""

import re

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.tests.conftest import make_institution_member
from apps.profiles import publication
from apps.profiles.tests.test_publication import make_ready

pytestmark = pytest.mark.django_db


@pytest.fixture
def artists():
    return [
        publication.publish(make_ready(f"a{i}@example.invalid", f"Teatr Wybór {i}"))
        for i in range(1, 5)
    ]


@pytest.fixture
def institution_client():
    user = make_institution_member()
    user.email_confirmed_at = timezone.now()
    user.save()
    client = Client()
    client.force_login(user)
    return client


def list_html(client, query=""):
    response = client.get(reverse("catalog:list") + query)
    assert response.status_code == 200
    return response.content.decode()


def test_anonymous_and_artist_get_no_checkboxes(artists, client):
    assert "data-pick" not in list_html(client)
    artist_client = Client()
    artist_client.force_login(artists[0].user)
    html = list_html(artist_client)
    assert "data-pick" not in html and "Zapytaj wybranych" not in html


def test_institution_gets_a_checkbox_per_card_and_the_bar(artists, institution_client):
    html = list_html(institution_client)
    assert html.count("data-pick ") == 4
    assert "Zapytaj wybranych (0/3)" in html
    assert 'formaction="/zapytania/nowe/"' in html
    assert "disabled" not in re.sub(r"<script.*?</script>", "", html)


def test_choice_in_the_url_is_checked_and_fourth_box_is_disabled(artists, institution_client):
    query = "?" + "&".join(f"artysta={a.slug}" for a in artists[:3])
    html = list_html(institution_client, query)
    assert html.count(" checked") == 3
    assert "Zapytaj wybranych (3/3)" in html
    assert re.search(rf'id="pick-{artists[3].slug}"[^>]*disabled', html)
    assert "hidden" not in re.search(r'<p class="catalog-pick__limit"[^>]*>', html).group(0)


def test_server_caps_a_crafted_url_to_three_and_drops_junk(artists, institution_client):
    slugs = [a.slug for a in artists]
    query = "?" + "&".join(f"artysta={s}" for s in slugs) + "&artysta=<script>x</script>"
    html = list_html(institution_client, query)
    assert html.count(" checked") == 3
    assert "<script>x" not in html


def test_choice_is_kept_in_filters_and_page_links(artists, institution_client, settings):
    html = list_html(institution_client, f"?artysta={artists[0].slug}&rodzaj=teatr")
    # filter form and pick form carry the choice as hidden fields
    assert f'name="artysta" value="{artists[0].slug}"' in html


def test_page_links_keep_the_choice(artists, institution_client, monkeypatch):
    from apps.catalog import listing

    monkeypatch.setattr(listing, "PAGE_SIZE", 2)
    html = list_html(institution_client, f"?artysta={artists[0].slug}")
    links = re.findall(r'href="([^"]*strona=[^"]*)"', html)
    assert links
    assert all(f"artysta={artists[0].slug}" in link for link in links)


def test_the_catalog_never_shows_artist_emails(artists, institution_client):
    html = list_html(institution_client)
    assert not [a.user.email for a in artists if a.user.email in html]
    assert get_user_model().objects.count() >= 5
