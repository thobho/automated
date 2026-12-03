"""US-3.5 in a real browser on a phone: from a published artist page, "Zapytaj o tę ofertę" opens
the inquiry form with that offer chosen, "Sprawdź termin" opens it without an offer, and the
chosen offer survives the login round trip. Synthetic data in the live database the server
uses."""

import uuid
from datetime import timedelta

import pytest
from axe_playwright_python.sync_playwright import Axe

OFFER_LABEL = "Oferta artysty (opcjonalnie)"


def _seed():
    from django.utils import timezone

    from apps.accounts import services as accounts
    from apps.accounts.tests.conftest import make_institution_member
    from apps.artists.models import Offer
    from apps.profiles import publication
    from apps.profiles.tests.test_publication import make_ready
    from apps.trust import services as trust

    # Letters only: random digits in the name can read as a phone number and block publishing (D9).
    tag = "".join(chr(97 + int(c, 16)) for c in uuid.uuid4().hex[:8])
    artist = publication.publish(
        make_ready(f"e2e-termin-{tag}@example.invalid", f"Teatr Terminów {tag}")
    )
    offer = Offer.objects.filter(artist=artist).order_by("position", "pk").first()
    user = make_institution_member(f"e2e-termin-szkola-{tag}@example.invalid")
    user.email_confirmed_at = timezone.now()
    user.save()
    # Never publish legal documents here (see test_inquiry_form.py).
    required = [kind for kind in ("terms", "privacy") if trust.current(kind) is not None]
    if required:
        trust.record_acceptance(user, required)
    _, token, _ = accounts.create_challenge(user)
    return {
        "slug": artist.slug,
        "offer_id": str(offer.pk),
        "offer_title": offer.title,
        "token": token,
    }


@pytest.fixture
def data(django_db_blocker):
    with django_db_blocker.unblock():
        yield _seed()


def _serious(page):
    violations = Axe().run(page).response["violations"]
    return [v for v in violations if v["impact"] in ("critical", "serious")]


def test_offer_link_opens_the_form_with_the_offer_and_keeps_it_after_login(
    browser, base_url, data, shot_dir
):
    from django.utils import timezone

    artist_path = f"/artysci/{data['slug']}/"
    form_path = f"/zapytania/nowe/{data['slug']}/"
    context = browser.new_context(viewport={"width": 360, "height": 740})
    page = context.new_page()
    assert page.goto(base_url + artist_path).status == 200
    assert not _serious(page)
    content = page.content()
    assert "mailto:" not in content and "tel:" not in content  # D9

    # "Sprawdź termin" in the inquiry section: the form, no offer chosen.
    section = page.locator("#inquiry")
    section.get_by_role("link", name="Sprawdź termin").click()
    page.wait_for_load_state()
    assert page.url == base_url + form_path
    assert page.get_by_label(OFFER_LABEL).input_value() == ""

    # "Zapytaj o tę ofertę" on the offer card: the form with that offer chosen.
    page.goto(base_url + artist_path)
    card = page.locator(".offer", has_text=data["offer_title"]).first
    link = card.get_by_role("link", name="Zapytaj o tę ofertę")
    link.scroll_into_view_if_needed()
    page.screenshot(path=str(shot_dir / "artist-page-offer-link.png"), full_page=False)
    link.click()
    page.wait_for_load_state()
    assert page.url == f"{base_url}{form_path}?oferta={data['offer_id']}"
    assert page.get_by_label(OFFER_LABEL).input_value() == data["offer_id"]
    assert not _serious(page)
    page.screenshot(path=str(shot_dir / "inquiry-form-offer-preselected.png"), full_page=True)

    # Fill in, go to log in, come back through the e-mailed link: the offer is still chosen.
    day = (timezone.localdate() + timedelta(days=21)).isoformat()
    page.get_by_label("Data (albo początek przedziału)").fill(day)
    page.get_by_label("Liczba dzieci").fill("24")
    page.get_by_label("Miejsce").fill("Szkoła Podstawowa nr 3, Opole")
    page.get_by_role("button", name="Zapisz i przejdź do logowania").click()
    page.wait_for_load_state()
    assert "/logowanie/" in page.url
    page.goto(f"{base_url}/logowanie/link/?t={data['token']}&next={form_path}")
    page.locator("main").get_by_role("button").first.click()
    page.wait_for_load_state()
    assert page.url.endswith(form_path)
    assert page.get_by_label(OFFER_LABEL).input_value() == data["offer_id"]
    assert page.get_by_label("Liczba dzieci").input_value() == "24"
    assert page.get_by_label("Data (albo początek przedziału)").input_value() == day
    context.close()


def test_a_foreign_offer_parameter_opens_the_form_without_an_offer(browser, base_url, data):
    page = browser.new_page()
    response = page.goto(f"{base_url}/zapytania/nowe/{data['slug']}/?oferta=999999999")
    assert response.status == 200
    assert page.get_by_label(OFFER_LABEL).input_value() == ""
    page.close()
