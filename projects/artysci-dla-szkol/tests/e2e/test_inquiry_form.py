"""The inquiry form (US-5.1) in a real browser on a phone: an anonymous visitor fills it in, is
sent to log in, follows the login link and finds every value still in the form; errors are in
Polish; the summary has "Wyślij" (sending: test_inquiry_send.py). Synthetic data in the live
database the server uses."""

import uuid
from datetime import timedelta

import pytest
from axe_playwright_python.sync_playwright import Axe


def _seed():
    from django.utils import timezone

    from apps.accounts import services as accounts
    from apps.accounts.tests.conftest import make_institution_member
    from apps.profiles import publication
    from apps.profiles.tests.test_publication import make_ready
    from apps.trust import services as trust

    # Letters only: random digits in the name can read as a phone number and block publishing (D9).
    tag = "".join(chr(97 + int(c, 16)) for c in uuid.uuid4().hex[:8])
    artist = publication.publish(
        make_ready(f"e2e-inq-{tag}@example.invalid", f"Teatr Zapytań {tag}")
    )
    user = make_institution_member(f"e2e-inq-szkola-{tag}@example.invalid")
    user.email_confirmed_at = timezone.now()
    user.save()
    # Never publish legal documents here: that would switch on the acceptance gate for the other
    # browser tests sharing this database. Accept them only when they already exist.
    required = [kind for kind in ("terms", "privacy") if trust.current(kind) is not None]
    if required:
        trust.record_acceptance(user, required)
    _, token, _ = accounts.create_challenge(user)
    return {"slug": artist.slug, "token": token, "name": artist.name, "user_id": user.pk}


@pytest.fixture
def data(django_db_blocker):
    with django_db_blocker.unblock():
        yield _seed()


def test_anonymous_form_survives_login(browser, base_url, data, shot_dir):
    from django.utils import timezone

    day = (timezone.localdate() + timedelta(days=20)).isoformat()
    form_path = f"/zapytania/nowe/{data['slug']}/"
    context = browser.new_context(viewport={"width": 360, "height": 740})
    page = context.new_page()
    assert page.goto(base_url + form_path).status == 200
    assert page.get_by_role("heading", level=1).inner_text().endswith(data["name"])
    assert page.locator("[style]").count() == 0
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    violations = Axe().run(page).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]

    # A past date and 0 children: Polish errors at the fields, nothing saved.
    page.get_by_label("Data (albo początek przedziału)").fill("2020-01-01")
    page.get_by_label("Liczba dzieci").fill("0")
    page.get_by_label("Miejsce").fill("Szkoła Podstawowa nr 7, Wrocław")
    page.get_by_role("button", name="Zapisz i przejdź do logowania").click()
    page.wait_for_load_state()
    assert "Data nie może być z przeszłości." in page.content()
    assert "Podaj liczbę dzieci od 1 do 1000." in page.content()
    page.screenshot(path=str(shot_dir / "inquiry-form-errors.png"), full_page=True)

    page.get_by_label("Data (albo początek przedziału)").fill(day)
    page.get_by_label("Liczba dzieci").fill("27")
    page.get_by_label("Klasy (np. 2a, 2b)").fill("2a, 2b")
    page.get_by_label("Budżet (zł, opcjonalnie)").fill("900")
    page.get_by_label("Uwagi o sali i warunkach").fill("Aula na parterze")
    page.get_by_role("button", name="Zapisz i przejdź do logowania").click()
    page.wait_for_load_state()
    assert "/logowanie/" in page.url and "next=" in page.url

    # Follow the login link (token minted in the database, same browser).
    page.goto(f"{base_url}/logowanie/link/?t={data['token']}&next={form_path}")
    page.locator("main").get_by_role("button").first.click()
    page.wait_for_load_state()
    assert page.url.endswith(form_path)
    assert page.get_by_label("Liczba dzieci").input_value() == "27"
    assert page.get_by_label("Klasy (np. 2a, 2b)").input_value() == "2a, 2b"
    assert page.get_by_label("Data (albo początek przedziału)").input_value() == day
    assert page.get_by_label("Budżet (zł, opcjonalnie)").input_value() == "900"
    assert page.get_by_label("Uwagi o sali i warunkach").input_value() == "Aula na parterze"
    page.screenshot(path=str(shot_dir / "inquiry-form-after-login.png"), full_page=True)

    page.get_by_role("button", name="Zapisz szkic").click()
    page.wait_for_load_state()
    assert "/zapytania/" in page.url and "/nowe/" not in page.url
    assert page.get_by_role("button", name="Wyślij").is_enabled()
    violations = Axe().run(page).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]
    page.screenshot(path=str(shot_dir / "inquiry-summary.png"), full_page=True)


def _seed_unconfirmed():
    """A published artist and a logged-in institution member whose e-mail is not confirmed yet
    (session cookie from `force_login`), plus a login link token for the "phone"."""
    from django.conf import settings
    from django.test import Client

    from apps.accounts.models import User

    seeded = _seed()
    user = User.objects.get(pk=seeded["user_id"])
    user.email_confirmed_at = None
    user.save()
    client = Client()
    client.force_login(user)
    seeded["cookie"] = (
        settings.SESSION_COOKIE_NAME,
        client.cookies[settings.SESSION_COOKIE_NAME].value,
    )
    return seeded


@pytest.fixture
def unconfirmed(django_db_blocker):
    with django_db_blocker.unblock():
        yield _seed_unconfirmed()


def test_unconfirmed_member_draft_opens_in_another_browser(
    browser, base_url, unconfirmed, shot_dir
):
    form_path = f"/zapytania/nowe/{unconfirmed['slug']}/"
    host = base_url.split("://", 1)[1].split("/")[0].split(":")[0]
    laptop = browser.new_context()
    name, value = unconfirmed["cookie"]
    laptop.add_cookies([{"name": name, "value": value, "domain": host, "path": "/"}])
    page = laptop.new_page()
    assert page.goto(base_url + form_path).status == 200
    assert page.get_by_text("Szkic zapiszemy na koncie placówki").is_visible()
    page.get_by_label("Elastycznie").check()
    page.get_by_label("Liczba dzieci").fill("31")
    page.get_by_label("Uwagi o sali i warunkach").fill("Sala gimnastyczna")
    page.get_by_role("button", name="Zapisz i przejdź do logowania").click()
    page.wait_for_load_state()
    assert "/logowanie/" in page.url and "next=/zapytania/" in page.url
    draft_path = page.url.split("next=", 1)[1]

    # The e-mailed link opened on a phone: a fresh browser with no session.
    phone = browser.new_context(viewport={"width": 360, "height": 740}).new_page()
    phone.goto(f"{base_url}/logowanie/link/?t={unconfirmed['token']}&next={draft_path}")
    phone.locator("main").get_by_role("button").first.click()
    phone.wait_for_load_state()
    assert phone.url.endswith(draft_path)
    body = phone.locator("main").inner_text()
    assert "31" in body and "Sala gimnastyczna" in body
    assert phone.get_by_role("button", name="Wyślij").is_enabled()
    violations = Axe().run(phone).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]
    phone.screenshot(path=str(shot_dir / "inquiry-draft-after-confirmation.png"), full_page=True)
