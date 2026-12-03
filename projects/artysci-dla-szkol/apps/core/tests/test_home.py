"""Home page (US-12.3): hero for schools, the two audience sections, three steps, the catalog
teaser with 0, 3 and 8 artists, search and share tags, and no invented numbers."""

import re
from html.parser import HTMLParser

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.tests.conftest import make_artist, queue  # noqa: F401  (fixture)
from apps.catalog import listing
from apps.catalog.tests.test_listing import fake_published, published

pytestmark = pytest.mark.django_db

URL = "/"


class MainText(HTMLParser):
    """The text a visitor reads inside <main> (no tag names, attributes, scripts or styles)."""

    def __init__(self, html: str):
        super().__init__()
        self.depth = 0
        self.skip = 0
        self.parts: list[str] = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "main":
            self.depth += 1
        if tag in ("script", "style"):
            self.skip += 1

    def handle_endtag(self, tag):
        if tag == "main":
            self.depth -= 1
        if tag in ("script", "style"):
            self.skip -= 1

    def handle_data(self, data):
        if self.depth and not self.skip:
            self.parts.append(data)

    @property
    def text(self) -> str:
        return " ".join(" ".join(self.parts).split())


def get(client=None) -> str:
    response = (client or Client()).get(URL)
    assert response.status_code == 200
    return response.content.decode()


def teaser_count(html: str) -> int:
    return html.count("data-home-artist")


# --- structure --------------------------------------------------------------------------------


def test_hero_sections_and_steps():
    html = get()
    assert html.count("<h1") == 1
    assert "Artyści na szkolne wydarzenia, zajęcia profilaktyczne i warsztaty" in html
    assert 'id="dla-szkol"' in html and 'id="dla-artystow"' in html
    assert 'id="jak-to-dziala"' in html
    # three benefits in each audience section, three steps
    for anchor in ("dla-szkol", "dla-artystow"):
        section = html.split(f'id="{anchor}"')[1].split("</section>")[0]
        assert section.count('class="home-benefits__title"') == 3
    assert html.count('class="home-steps__item"') == 3
    assert "Zweryfikowany przez serwis" in html


def test_primary_button_goes_to_the_catalog_and_secondary_to_the_inquiry_flow():
    html = get()
    primary = re.search(r'<a class="button button--lg" href="([^"]+)" data-home-primary>', html)
    assert primary and primary.group(1) == reverse("catalog:list")
    # anonymous: asking needs a school account, so the second button starts there
    assert f'button--secondary" href="{reverse("institutions:register")}"' in html
    assert f'href="{reverse("artists:register")}"' in html


def test_logged_in_visitor_gets_the_steps_instead_of_registration():
    client = Client()
    client.force_login(make_artist("zalogowany@example.invalid"))
    html = get(client)
    assert 'button--secondary" href="#jak-to-dziala"' in html
    assert reverse("institutions:register") not in html.split("<main")[1]
    assert reverse("artists:register") not in html.split("<main")[1]


def test_menu_anchors_land_on_the_sections():
    html = get()
    assert 'href="/#dla-szkol"' in html and 'href="/#dla-artystow"' in html


# --- teaser -----------------------------------------------------------------------------------


def test_no_artists_shows_the_empty_state():
    html = get()
    assert teaser_count(html) == 0
    assert "data-home-empty" in html
    assert "W katalogu nie ma jeszcze artystów" in html


def test_three_artists_are_all_shown():
    for number in range(3):
        fake_published(number)
    html = get()
    assert teaser_count(html) == 3
    assert "data-home-empty" not in html
    assert f'href="{reverse("profiles:public", args=["artysta-00"])}"' in html


def test_eight_artists_show_six():
    for number in range(8):
        fake_published(number)
    html = get()
    assert teaser_count(html) == 6
    assert "Zobacz wszystkich artystów w katalogu" in html


def test_a_real_publication_appears_with_its_type_and_initial(queue):  # noqa: F811
    artist = published("prawdziwy@example.invalid", "Teatr Na Start")
    html = get()
    card = html.split("data-home-artist")[1]
    assert "Teatr Na Start" in card
    assert reverse("profiles:public", args=[artist.slug]) in card
    assert "home-artist__initial" in card


def test_verified_badge_follows_the_catalog(monkeypatch):
    first = fake_published(1)
    fake_published(2)
    monkeypatch.setattr(listing, "is_verified", lambda artist_id: artist_id == first.pk)
    teaser = get().split("data-home-teaser")[1].split("</ul>")[0]
    assert teaser.count("Zweryfikowany przez serwis") == 1


# --- search, share, safety ----------------------------------------------------------------------


def test_title_description_and_open_graph(settings):
    settings.SITE_URL = "https://artysci.example.invalid"
    html = get()
    title = re.search(r"<title>(.*?)</title>", html, re.S).group(1).strip()
    assert title.startswith("Artyści dla szkół")
    description = re.search(r'<meta name="description" content="([^"]+)">', html).group(1)
    assert 50 < len(description) <= 155
    assert '<link rel="canonical" href="https://artysci.example.invalid/">' in html
    assert '<meta property="og:type" content="website">' in html
    assert f'<meta property="og:title" content="{title}">' in html
    assert re.search(
        r'<meta property="og:image" content="https://artysci\.example\.invalid/static/[^"]+\.png">',
        html,
    )


def test_no_numbers_about_the_service():
    """With no artists the page has no digit at all in its visible text: nothing like "500 szkół"
    or "120 artystów". With artists, every digit comes from their (database) names."""
    assert not re.search(r"\d", MainText(get()).text)
    for number in range(3):
        fake_published(number)
    text = MainText(get()).text
    for number in range(3):
        text = text.replace(f"Artysta {number:02d}", "")
    assert not re.search(r"\d", text), text


def test_no_inline_code_and_no_contact_data():
    fake_published(1)
    html = get()
    assert "<script>" not in html and " style=" not in html and "<style" not in html
    assert "mailto:" not in html and "tel:" not in html


def test_home_is_the_current_menu_item():
    assert 'class="wordmark" translate="no" href="/" aria-current="page"' in get()
