"""Site shell (US-12.2): header with wordmark and menu, the phone menu button, skip link,
aria-current, footer and messages, for an anonymous visitor and a logged-in artist."""

import re
from html.parser import HTMLParser

import pytest
from django.contrib.messages import constants
from django.contrib.messages.storage.base import Message
from django.template.loader import render_to_string
from django.test import Client, RequestFactory
from django.urls import reverse

from apps.core.context import current_section, site_shell
from apps.core.templatetags.shell import unread_label
from apps.inquiries.tests.conftest import (  # noqa: F401  (fixtures)
    _jobs_in_memory,
    artist,
    clock,
    legal_documents,
    logged_in,
    member,
    queue,
)
from apps.inquiries.tests.test_inbox import make_inquiry
from apps.trust import services as trust

FOCUSABLE = {"a", "button", "input", "select", "textarea", "summary"}


class Tags(HTMLParser):
    """Start tags in document order with their attributes."""

    def __init__(self, html: str):
        super().__init__()
        self.tags: list[tuple[str, dict]] = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, {k: v or "" for k, v in attrs}))

    def first_focusable(self):
        for tag, attrs in self.tags:
            if tag in FOCUSABLE and attrs.get("type") != "hidden":
                return tag, attrs
        return None

    def with_current(self):
        return [a for t, a in self.tags if a.get("aria-current") == "page"]


def page(client, path):
    response = client.get(path)
    assert response.status_code == 200
    return response.content.decode()


# --- anonymous visitor -------------------------------------------------------------------------


@pytest.mark.django_db
def test_anonymous_header_menu_and_footer(settings):
    settings.CONTACT_EMAIL = "kontakt@example.invalid"
    html = page(Client(), "/")
    tags = Tags(html)

    # Skip link: the first focusable element, pointing at <main id="main">.
    tag, attrs = tags.first_focusable()
    assert tag == "a" and attrs["class"] == "skip-link" and attrs["href"] == "#main"
    assert '<main id="main" tabindex="-1">' in html

    # Typographic wordmark (text, no image) linking home.
    wordmark = next(a for t, a in tags.tags if "wordmark" in a.get("class", ""))
    assert wordmark["href"] == "/"
    assert re.search(r'class="wordmark"[^>]*>Artyści dla szkół</a>', html)
    assert "<img" not in html.split("</header>")[0]

    # Menu: the four entries for a visitor, in order, and no account links.
    nav = html.split('id="site-menu"')[1].split("</nav>")[0]
    labels = re.findall(r'class="site-nav__link[^"]*" href="([^"]+)"[^>]*>([^<]+)<', nav)
    assert labels == [
        ("/artysci/", "Katalog"),
        ("/#dla-szkol", "Dla szkół"),
        ("/#dla-artystow", "Dla artystów"),
        ("/logowanie/", "Zaloguj"),
    ]
    assert "Wyloguj" not in html and "Ustawienia konta" not in html

    # Phone menu button: a real button controlling the menu, collapsed state announced.
    button = next(a for t, a in tags.tags if "data-menu-toggle" in a)
    assert button["type"] == "button"
    assert button["aria-expanded"] == "false"
    assert button["aria-controls"] == "site-menu"

    # Footer: one sentence, the legal links and the contact address from settings.
    footer = html.split("<footer")[1]
    assert "łączy szkoły i przedszkola z artystami" in footer
    for url in ("trust:terms", "trust:privacy", "trust:cookies"):
        assert f'href="{reverse(url)}"' in footer
    assert re.search(
        r'Kontakt: <span class="site-footer__email">kontakt@example.invalid</span>', footer
    )
    assert "mailto:" not in html


@pytest.mark.django_db
def test_footer_has_no_contact_line_without_an_address(settings):
    settings.CONTACT_EMAIL = ""
    html = page(Client(), "/")
    assert "site-footer__contact" not in html and "Regulamin" in html


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "label"),
    [("/", "Artyści dla szkół"), ("/artysci/", "Katalog"), ("/logowanie/", "Zaloguj")],
)
def test_current_page_is_marked(path, label):
    html = page(Client(), path)
    current = Tags(html).with_current()
    assert len(current) == 1
    href = current[0]["href"]
    assert re.search(rf'href="{re.escape(href)}"[^>]*aria-current="page"[^>]*>{label}<', html)


@pytest.mark.django_db
def test_page_outside_the_menu_marks_nothing(legal_documents):  # noqa: F811
    html = page(Client(), reverse("trust:terms"))
    assert Tags(html).with_current() == []


@pytest.mark.django_db
def test_shell_has_no_inline_script_or_style():
    html = page(Client(), "/")
    assert not re.search(r"<script(?![^>]*\ssrc=)", html)
    assert "<style" not in html and " style=" not in html
    assert not re.search(r"\son[a-z]+=", html)
    # The menu script is local and not deferred (it sets the "js" class before first paint).
    assert re.search(r'<script src="/static/core/menu\.js">', html)
    assert 'href="/static/core/shell.css"' in html


# --- logged-in artist ---------------------------------------------------------------------------


@pytest.fixture
def artist_in(artist):  # noqa: F811
    """A published artist who accepted the current legal documents."""
    trust.record_acceptance(artist.user, ["terms", "privacy"])
    return artist


@pytest.mark.django_db
def test_artist_with_two_unread_sees_count_and_account_links(member, artist_in):  # noqa: F811
    make_inquiry(member, [artist_in])
    make_inquiry(member, [artist_in])
    client = logged_in(artist_in.user)
    html = page(client, "/")

    nav = html.split('id="site-menu"')[1].split("</nav>")[0]
    assert re.search(
        r'id="inbox-link"[^>]*>Zapytania <span[^>]*id="inbox-unread">\(2 nowe\)</span>', nav
    )
    assert "Ustawienia konta" in nav and "Wyloguj" in nav and "Zaloguj" not in nav
    # The count also shows on the collapsed phone menu button.
    assert re.search(r'site-header__toggle-count" aria-hidden="true">2<', html)
    # Logout is a POST form with a CSRF token.
    form = re.search(
        r'<form class="site-nav__form" method="post" action="/wyloguj/">(.*?)</form>', nav, re.S
    )
    assert form and 'name="csrfmiddlewaretoken"' in form.group(1)

    inbox = page(client, reverse("inquiries:inbox"))
    assert re.search(r'id="inbox-link" aria-current="page"', inbox)


@pytest.mark.django_db
def test_logout_from_the_header_is_post_only(artist_in):
    client = logged_in(artist_in.user)
    assert client.get(reverse("accounts:logout")).status_code == 405
    assert "Wyloguj" in page(client, "/")
    response = client.post(reverse("accounts:logout"))
    assert response.status_code == 302
    html = page(client, "/")
    assert "Wyloguj" not in html and "Zaloguj" in html


@pytest.mark.django_db
def test_institution_member_has_no_inbox_link_or_count(member):  # noqa: F811
    html = page(logged_in(member.user), "/")
    assert "inbox-link" not in html and "site-header__toggle-count" not in html
    assert "Wyloguj" in html


# --- messages ------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_messages_use_the_alert_component():
    request = RequestFactory().get("/")
    from django.contrib.auth.models import AnonymousUser

    request.user = AnonymousUser()
    messages = [
        Message(constants.SUCCESS, "Zapisano zmiany."),
        Message(constants.ERROR, "Nie udało się."),
        Message(constants.WARNING, "Sprawdź datę."),
        Message(constants.INFO, "Wysłaliśmy e-mail."),
        Message(constants.DEBUG, "Tylko dla nas."),
    ]
    html = render_to_string("base.html", {"messages": messages}, request=request)
    region = html.split('class="site-messages" role="status">')[1].split("</main>")[0]
    found = re.findall(
        r'class="alert alert--(\w+)">\s*<strong class="alert__title">([^<]+)</strong>'
        r"\s*<p>([^<]+)</p>",
        region,
    )
    assert found == [
        ("success", "Gotowe", "Zapisano zmiany."),
        ("error", "Błąd", "Nie udało się."),
        ("warning", "Uwaga", "Sprawdź datę."),
        ("info", "Informacja", "Wysłaliśmy e-mail."),
        ("info", "Informacja", "Tylko dla nas."),
    ]


@pytest.mark.django_db
def test_no_message_region_without_messages():
    assert "site-messages" not in page(Client(), "/")


# --- context ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("n", "label"),
    [
        (1, "1 nowe"),
        (2, "2 nowe"),
        (4, "4 nowe"),
        (5, "5 nowych"),
        (12, "12 nowych"),
        (14, "14 nowych"),
        (22, "22 nowe"),
        (25, "25 nowych"),
        (102, "102 nowe"),
        (112, "112 nowych"),
    ],
)
def test_unread_label_uses_polish_plural_forms(n, label):
    assert unread_label(n) == label


def test_current_section_without_a_resolved_url(settings):
    request = RequestFactory().get("/")
    assert current_section(request) == ""
    settings.CONTACT_EMAIL = "biuro@example.invalid"
    assert site_shell(request) == {"nav_current": "", "contact_email": "biuro@example.invalid"}
