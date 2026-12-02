"""Institution and artist inquiry screens in the new look (US-12.6) at 360 and 1440 px: inquiry form
(with errors next to the fields), summary, offers side by side, accept confirmation, artist inbox,
received inquiry with its answer forms, account settings. Each: no sideways overflow, no critical
or serious axe violation, a screenshot for the reviewer. Synthetic data (`example.invalid`)."""

import pytest
from axe_playwright_python.sync_playwright import Axe

from tests.e2e.test_inquiry_decision import _seed

WIDTHS = [360, 1440]


@pytest.fixture
def data(django_db_blocker):
    with django_db_blocker.unblock():
        yield _seed()


def _check(page, width, shot_dir, name):
    scroll_width = page.evaluate("document.documentElement.scrollWidth")
    assert scroll_width <= width, f"{name}: horizontal overflow at {width} px: {scroll_width}"
    assert page.locator("[style]").count() == 0
    violations = Axe().run(page).response["violations"]
    bad = [
        f"{v['id']}: {[n['target'] for n in v['nodes']]}"
        for v in violations
        if v["impact"] in ("critical", "serious")
    ]
    assert not bad, f"{name} at {width} px: {bad}"
    page.screenshot(path=str(shot_dir / f"institution-{name}-{width}.png"), full_page=True)


def _login(browser, base_url, token, next_path, width):
    context = browser.new_context(viewport={"width": width, "height": 900}, has_touch=width < 768)
    page = context.new_page()
    page.goto(f"{base_url}/logowanie/link/?t={token}&next={next_path}")
    page.locator("main").get_by_role("button").first.click()
    page.wait_for_load_state()
    return page


@pytest.mark.parametrize("width", WIDTHS)
def test_school_screens(browser, base_url, data, shot_dir, width):
    inquiry = data["inquiry"]
    page = _login(
        browser, base_url, data["tokens"]["school"], f"/zapytania/{inquiry}/wyslane/", width
    )
    assert page.locator("#compare").is_visible()
    _check(page, width, shot_dir, "compare")
    if width < 768:
        # Stacked: a fact row is as wide as the screen, not a table column.
        assert page.locator("#compare tbody tr").first.bounding_box()["width"] > width * 0.8

    page.get_by_role("link", name=f"Akceptuj ofertę: {data['names'][0]}").click()
    page.wait_for_load_state()
    _check(page, width, shot_dir, "accept")

    page.goto(f"{base_url}/konto/")
    _check(page, width, shot_dir, "settings")
    page.get_by_label("Nowy adres e-mail").fill("zly")
    page.get_by_role("button", name="Zmień adres").click()
    page.wait_for_load_state()
    assert page.locator("#email-error").is_visible()
    _check(page, width, shot_dir, "settings-error")


@pytest.mark.parametrize("width", WIDTHS)
def test_artist_screens(browser, base_url, data, shot_dir, width):
    inquiry = data["inquiry"]
    page = _login(browser, base_url, data["tokens"]["a"], "/panel/zapytania/", width)
    assert page.locator("#inbox-list").is_visible()
    _check(page, width, shot_dir, "inbox")

    page.goto(f"{base_url}/zapytania/{inquiry}/otrzymane/")
    assert page.locator("#my-answer").count() + page.locator("#offer-form").count() >= 1
    _check(page, width, shot_dir, "received")


@pytest.mark.parametrize("width", WIDTHS)
def test_offer_form_errors_next_to_fields(
    browser, base_url, data, shot_dir, width, django_db_blocker
):
    from apps.inquiries.models import InquiryRecipient, RecipientOffer

    with django_db_blocker.unblock():
        # Artist B has not answered yet: the answer forms are shown.
        row = InquiryRecipient.objects.get(
            inquiry_id=data["inquiry"], artist__name=data["names"][1]
        )
        RecipientOffer.objects.filter(recipient=row).delete()
        row.status = "new"
        row.save()
    page = _login(
        browser, base_url, data["tokens"]["b"], f"/zapytania/{data['inquiry']}/otrzymane/", width
    )
    page.get_by_role("button", name="Wyślij ofertę").click()
    page.wait_for_load_state()
    error = page.locator("#offer-price_pln-error")
    assert error.is_visible()
    assert page.locator("#id_offer-price_pln").get_attribute("aria-invalid") == "true"
    # The message sits right under its input.
    field_box = page.locator("#id_offer-price_pln").bounding_box()
    error_box = error.bounding_box()
    assert 0 <= error_box["y"] - (field_box["y"] + field_box["height"]) < 60
    _check(page, width, shot_dir, "offer-errors")


@pytest.fixture
def form_data(django_db_blocker):
    from tests.e2e.test_inquiry_form import _seed as seed_form

    with django_db_blocker.unblock():
        yield seed_form()


@pytest.mark.parametrize("width", WIDTHS)
def test_inquiry_form_and_its_errors(browser, base_url, form_data, shot_dir, width):
    page = browser.new_context(viewport={"width": width, "height": 900}).new_page()
    page.goto(f"{base_url}/zapytania/nowe/{form_data['slug']}/")
    _check(page, width, shot_dir, "form")
    page.get_by_label("Data (albo początek przedziału)").fill("2020-01-01")
    page.get_by_label("Liczba dzieci").fill("0")
    page.get_by_role("button", name="Zapisz i przejdź do logowania").click()
    page.wait_for_load_state()
    assert page.locator("#form-error").is_visible()
    error = page.locator("#children_count-error")
    assert error.is_visible()
    field_box = page.locator("#id_children_count").bounding_box()
    error_box = error.bounding_box()
    assert 0 <= error_box["y"] - (field_box["y"] + field_box["height"]) < 60
    _check(page, width, shot_dir, "form-errors")


@pytest.mark.parametrize("width", WIDTHS)
def test_draft_summary_and_email_change_pages(
    browser, base_url, form_data, shot_dir, width, django_db_blocker
):
    from apps.accounts.models import User
    from apps.artists.models import Artist
    from apps.inquiries import services
    from apps.institutions.services import member_for

    with django_db_blocker.unblock():
        member = member_for(User.objects.get(pk=form_data["user_id"]))
        artist = Artist.objects.get(slug=form_data["slug"])
        draft = services.save_draft(
            member,
            artist,
            {
                "date_kind": "flexible",
                "place": "Aula Szkoły Podstawowej",
                "children_count": 25,
                "notes": "Zapytanie robocze do sprawdzenia.",
            },
        )
    page = _login(browser, base_url, form_data["token"], f"/zapytania/{draft.pk}/", width)
    assert page.locator("main form button[type=submit]").count() >= 1
    _check(page, width, shot_dir, "summary")

    page.goto(f"{base_url}/konto/")
    page.get_by_label("Nowy adres e-mail").fill("nowy-adres@example.invalid")
    page.get_by_role("button", name="Zmień adres").click()
    page.wait_for_load_state()
    assert page.locator("#id_change_code").is_visible()
    _check(page, width, shot_dir, "email-change-sent")

    page.locator("#id_change_code").fill("000000")
    page.get_by_role("button", name="Potwierdź nowy adres").click()
    page.wait_for_load_state()
    assert page.locator("#change-code-error").is_visible()
    _check(page, width, shot_dir, "email-change-code-error")
