"""The public screens in the new look (US-12.4) in a real browser at 360 and 1440 px: catalog (with
results, filtered to nothing, a folded filter panel on a phone), login, wrong code, registration of
an artist and an institution, "check your mailbox", the three legal pages, 403 and 404. Each page:
no sideways overflow, no critical or serious axe violation, a screenshot for the reviewer.
Synthetic data in the live database the server uses (`example.invalid`), removed afterwards."""

import contextlib
import uuid

import pytest
from axe_playwright_python.sync_playwright import Axe

WIDTHS = [360, 1440]


@pytest.fixture
def catalog_entry(django_db_blocker):
    from datetime import timedelta

    from django.utils import timezone

    from apps.accounts.tests.conftest import make_artist
    from apps.artists.models import Artist, PublicationStatus
    from apps.catalog.models import CatalogEntry

    tag = uuid.uuid4().hex[:8]
    with django_db_blocker.unblock():
        user = make_artist(f"e2e-pub-{tag}@example.invalid")
        artist = Artist.objects.get(user=user)
        artist.name = f"Teatr Iskra {tag}"
        artist.slug = f"teatr-iskra-{tag}"
        artist.publication_status = PublicationStatus.PUBLISHED
        artist.save()
        CatalogEntry.objects.create(
            artist=artist,
            slug=artist.slug,
            name=artist.name,
            artist_type="theatre",
            voivodeships=["dolnoslaskie"],
            age_groups=["kindergarten"],
            price_from=700,
            published_at=timezone.now() - timedelta(days=1),
        )
        try:
            yield tag
        finally:
            user.delete()


def _serve(page, url_glob, template, context, status=200):
    """Answer `url_glob` with a template rendered by this process (no database rows needed).

    Published legal documents cannot be removed and make every other e2e user accept them first, so
    pages that need them (legal texts, "check your mailbox" after registration) and the 404 (the dev
    server shows Django's technical page while DEBUG is on) are rendered here and served for the
    real URL; stylesheets and scripts still come from the live server."""
    from django.contrib.auth.models import AnonymousUser
    from django.template.loader import render_to_string
    from django.test import RequestFactory

    request = RequestFactory().get("/")
    request.user = AnonymousUser()
    body = render_to_string(template, context, request)
    page.route(
        url_glob,
        lambda route: route.fulfill(
            status=status, content_type="text/html; charset=utf-8", body=body
        ),
    )


@pytest.fixture
def artist_cookie(django_db_blocker):
    """A logged-in artist who has accepted whatever legal documents are published (those rows are
    kept as evidence, so the user is removed only when nothing protects it)."""
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.db.models import ProtectedError
    from django.test import Client

    from apps.artists.models import Artist
    from apps.trust import services as trust

    with django_db_blocker.unblock():
        user = get_user_model().objects.create_user(
            email=f"e2e-403-{uuid.uuid4().hex[:8]}@example.invalid"
        )
        Artist.objects.create(user=user, name="Zespół Żółw", city="Wrocław")
        trust.accept_pending(user, [d.id for d in trust.pending_acceptances(user)])
        client = Client()
        client.force_login(user)
        try:
            yield settings.SESSION_COOKIE_NAME, client.cookies[settings.SESSION_COOKIE_NAME].value
        finally:
            with contextlib.suppress(ProtectedError):
                user.delete()


def _check(page, width, shot_dir, name):
    """No sideways overflow, no critical or serious axe violation, one screenshot."""
    scroll_width = page.evaluate("document.documentElement.scrollWidth")
    assert scroll_width <= width, f"{name}: horizontal overflow at {width} px: {scroll_width}"
    violations = Axe().run(page).response["violations"]
    bad = [
        f"{v['id']}: {[n['target'] for n in v['nodes']]}"
        for v in violations
        if v["impact"] in ("critical", "serious")
    ]
    assert not bad, f"{name} at {width} px: {bad}"
    page.screenshot(path=str(shot_dir / f"public-{name}-{width}.png"), full_page=True)


def _page(browser, width):
    context = browser.new_context(viewport={"width": width, "height": 900}, has_touch=width < 768)
    return context, context.new_page()


@pytest.mark.parametrize("width", WIDTHS)
def test_catalog_results_and_filter_panel(browser, base_url, catalog_entry, shot_dir, width):
    context, page = _page(browser, width)
    page.goto(base_url + "/artysci/")
    assert page.locator("[data-catalog-card]").count() >= 1
    assert page.get_by_role("status").first.is_visible()
    # Unfiltered: the panel is open at every width.
    assert page.locator("[data-filter-panel]").get_attribute("open") is not None
    _check(page, width, shot_dir, "catalog")

    # A search folds the panel on a phone and keeps it open on a desktop; the summary reopens it.
    page.get_by_label("Szukaj").fill(f"Iskra {catalog_entry}")
    page.get_by_role("button", name="Pokaż artystów").click()
    page.wait_for_load_state()
    panel_open = page.locator("[data-filter-panel]").get_attribute("open") is not None
    assert panel_open == (width >= 768)
    page.locator("summary", has_text="Filtry").click()  # the summary toggles the panel
    assert page.get_by_label("Szukaj").is_visible() == (not panel_open)
    context.close()


@pytest.mark.parametrize("width", WIDTHS)
def test_catalog_empty_results_lead_to_notices(browser, base_url, shot_dir, width):
    context, page = _page(browser, width)
    page.goto(base_url + "/artysci/?q=zzzniematakiego&cena_max=1")
    assert page.get_by_text("Żaden artysta nie pasuje do tych filtrów").is_visible()
    cta = page.get_by_role("link", name="Opublikuj ogłoszenie, a artyści zgłoszą się sami")
    assert cta.is_visible()
    _check(page, width, shot_dir, "catalog-empty")
    context.close()


@pytest.mark.parametrize("width", WIDTHS)
def test_login_and_wrong_code_error_is_described(browser, base_url, shot_dir, width):
    context, page = _page(browser, width)
    page.goto(base_url + "/logowanie/")
    assert page.locator("h1", has_text="Logowanie").is_visible()
    _check(page, width, shot_dir, "login")

    # An invalid address: the error sits next to the field and is tied to it.
    page.get_by_label("Adres e-mail").fill("to-nie-adres")
    page.get_by_role("button", name="Wyślij link i kod").click()
    page.wait_for_load_state()
    field = page.get_by_label("Adres e-mail")
    assert field.get_attribute("aria-invalid") == "true"
    assert field.get_attribute("aria-describedby") == "email-error"
    assert "Podaj poprawny adres e-mail." in page.locator("#email-error").inner_text()
    _check(page, width, shot_dir, "login-error")

    # A valid address: the code step; a wrong code gives the error next to the code field.
    page.get_by_label("Adres e-mail").fill(f"e2e-{uuid.uuid4().hex[:8]}@example.invalid")
    page.get_by_role("button", name="Wyślij link i kod").click()
    page.wait_for_load_state()
    assert page.locator("h1", has_text="Sprawdź skrzynkę").is_visible()
    _check(page, width, shot_dir, "login-code")
    page.get_by_label("Kod z wiadomości").fill("000000")
    page.get_by_role("button", name="Zaloguj").click()
    page.wait_for_load_state()
    code = page.get_by_label("Kod z wiadomości")
    assert code.get_attribute("aria-invalid") == "true"
    assert "code-error" in code.get_attribute("aria-describedby").split()
    assert "nieprawidłowy" in page.locator("#code-error").inner_text()
    _check(page, width, shot_dir, "login-code-error")
    context.close()


@pytest.mark.parametrize("width", WIDTHS)
def test_artist_registration_and_confirmation_page(browser, base_url, shot_dir, width):
    context, page = _page(browser, width)
    page.goto(base_url + "/rejestracja/artysta/")
    _check(page, width, shot_dir, "register-artist")
    page.get_by_role("button", name="Załóż konto").click()  # empty: every error shown by its field
    page.wait_for_load_state()
    email = page.get_by_label("Adres e-mail")
    assert email.get_attribute("aria-describedby") == "email-error"
    assert page.locator("#accept-error").is_visible()
    _check(page, width, shot_dir, "register-artist-errors")

    page.get_by_label("Adres e-mail").fill(f"e2e-{uuid.uuid4().hex[:8]}@example.invalid")
    page.get_by_label("Nazwa (imię i nazwisko, zespół lub firma)").fill("Zespół Żółw")
    page.get_by_label("Akceptuję").check()
    # Registering needs published legal documents (see _serve): the answer page is rendered here.
    _serve(
        page,
        "**/rejestracja/artysta/",
        "artists/register_sent.html",
        {"email": "a@example.invalid", "next": "/artysta/kreator/", "rate_limited": False},
    )
    page.get_by_role("button", name="Załóż konto").click()
    page.wait_for_load_state()
    assert page.locator("h1", has_text="Sprawdź skrzynkę").is_visible()
    _check(page, width, shot_dir, "register-sent")
    context.close()


@pytest.mark.parametrize("width", WIDTHS)
def test_institution_registration(browser, base_url, shot_dir, width):
    context, page = _page(browser, width)
    page.goto(base_url + "/rejestracja/placowka/")
    _check(page, width, shot_dir, "register-institution")
    page.get_by_role("button", name="Załóż konto placówki").click()
    page.wait_for_load_state()
    assert page.locator("#email-error").is_visible()
    _check(page, width, shot_dir, "register-institution-errors")
    context.close()


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("path", ["/regulamin/", "/polityka-prywatnosci/", "/ciasteczka/"])
def test_legal_pages_have_a_readable_column(browser, base_url, shot_dir, width, path):
    from datetime import datetime
    from types import SimpleNamespace

    body = "\n\n".join(f"Akapit {i}. " + "To jest dłuższy tekst dokumentu. " * 12 for i in range(6))
    document = SimpleNamespace(
        get_kind_display="Regulamin",
        version=3,
        published_at=datetime(2026, 11, 2, 12, 0),
        body=body,
    )
    context, page = _page(browser, width)
    _serve(page, f"**{path}", "trust/document.html", {"document": document})
    assert page.goto(base_url + path).status == 200
    column = page.locator("article.prose").bounding_box()
    assert column["width"] <= 44 * 16 + 1  # 44 rem
    _check(page, width, shot_dir, "legal" + path.strip("/").replace("/", "-"))
    context.close()


@pytest.mark.parametrize("width", WIDTHS)
def test_403_page(browser, base_url, artist_cookie, shot_dir, width):
    context, page = _page(browser, width)
    name, value = artist_cookie
    host = base_url.split("://", 1)[1].split("/")[0].split(":")[0]
    context.add_cookies([{"name": name, "value": value, "domain": host, "path": "/"}])
    response = page.goto(base_url + "/placowka/")
    assert response.status == 403
    assert page.locator("h1", has_text="Brak dostępu").is_visible()
    page.get_by_role("link", name="Wróć na stronę główną").click()
    page.wait_for_load_state()
    assert page.url.rstrip("/") == base_url.rstrip("/")
    page.go_back()
    _check(page, width, shot_dir, "403")
    context.close()


@pytest.mark.parametrize("width", WIDTHS)
def test_404_page(browser, base_url, shot_dir, width):
    """The dev server shows Django's technical 404 (DEBUG), so the real 404.html is rendered here
    and served for the same URL (see _serve)."""
    context, page = _page(browser, width)
    _serve(page, "**/nie-ma-takiej-strony/", "404.html", {}, status=404)
    page.goto(base_url + "/nie-ma-takiej-strony/")
    assert page.locator("h1", has_text="Nie znaleziono strony").is_visible()
    assert page.get_by_role("link", name="Wróć na stronę główną").is_visible()
    _check(page, width, shot_dir, "404")
    context.close()
