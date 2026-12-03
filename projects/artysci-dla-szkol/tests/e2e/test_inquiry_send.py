"""Sending one inquiry to up to 3 artists (US-5.2) in a real browser on a phone: tick artists in the
catalog (a 4th box is disabled), open the form, send, and see each artist's contact. Synthetic data
(`example.invalid`) in the live database the server uses."""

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
    artists = [
        publication.publish(make_ready(f"e2e-send-{tag}-{i}@example.invalid", f"Zespol{tag} {i}"))
        for i in range(1, 5)
    ]
    user = make_institution_member(f"e2e-send-szkola-{tag}@example.invalid")
    user.email_confirmed_at = timezone.now()
    user.save()
    required = [kind for kind in ("terms", "privacy") if trust.current(kind) is not None]
    if required:
        trust.record_acceptance(user, required)
    _, token, _ = accounts.create_challenge(user)
    return {
        "tag": tag,
        "token": token,
        "artists": [(a.slug, a.name, a.user.email) for a in artists],
    }


@pytest.fixture
def data(django_db_blocker):
    with django_db_blocker.unblock():
        yield _seed()


def test_tick_send_and_see_contacts(browser, base_url, data, shot_dir):
    from django.utils import timezone

    day = (timezone.localdate() + timedelta(days=21)).isoformat()
    page = browser.new_context(viewport={"width": 360, "height": 740}).new_page()
    page.goto(f"{base_url}/logowanie/link/?t={data['token']}&next=/artysci/")
    page.locator("main").get_by_role("button").first.click()
    page.wait_for_load_state()

    assert page.goto(f"{base_url}/artysci/?q=Zespol{data['tag']}").status == 200
    boxes = page.locator("[data-pick]")
    assert boxes.count() == 4
    assert page.locator("[style]").count() == 0
    for index in range(3):
        boxes.nth(index).check()
    assert boxes.nth(3).is_disabled()
    assert page.get_by_text("Możesz wybrać najwyżej 3 artystów").is_visible()
    assert page.get_by_role("button", name="Zapytaj wybranych (3/3)").is_visible()
    violations = Axe().run(page).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]
    page.screenshot(path=str(shot_dir / "catalog-pick.png"), full_page=True)

    boxes.nth(2).uncheck()  # leave two artists (the catalog order is shuffled daily)
    assert not boxes.nth(3).is_disabled()
    ticked = [boxes.nth(i).get_attribute("value") for i in range(2)]
    page.get_by_role("button", name="Zapytaj wybranych (2/3)").click()
    page.wait_for_load_state()
    assert "/zapytania/nowe/" in page.url
    assert page.get_by_label("Oferta artysty (opcjonalnie)").count() == 0
    page.get_by_label("Data (albo początek przedziału)").fill(day)
    page.get_by_label("Liczba dzieci").fill("25")
    page.get_by_label("Uwagi o sali i warunkach").fill("Aula na parterze")
    page.get_by_role("button", name="Zapisz szkic").click()
    page.wait_for_load_state()
    page.get_by_role("button", name="Wyślij").click()
    page.wait_for_load_state()

    assert page.get_by_role("heading", level=1).inner_text() == "Zapytanie wysłane"
    contacts = page.locator("#contacts").inner_text()
    by_slug = {slug: (name, email) for slug, name, email in data["artists"]}
    for slug in ticked:
        name, email = by_slug[slug]
        assert name in contacts and email in contacts
    for slug, (_, email) in by_slug.items():
        if slug not in ticked:
            assert email not in contacts
    violations = Axe().run(page).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]
    page.screenshot(path=str(shot_dir / "inquiry-sent-contacts.png"), full_page=True)

    # The public page of a chosen artist never shows the contact.
    page.goto(f"{base_url}/artysci/{ticked[0]}/")
    assert by_slug[ticked[0]][1] not in page.content()
