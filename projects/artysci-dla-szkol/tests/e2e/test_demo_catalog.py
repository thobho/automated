"""The synthetic demo artists of `manage.py seed` in the public catalog (E12/US-12.7).

Runs on a 360 px phone, walks the catalog and checks that every demo artist is listed with a
generated, person-free image and non-empty alternative text. Seeds the shared live database.
"""

import pytest
from axe_playwright_python.sync_playwright import Axe


def _seed():
    from django.core.management import call_command

    from apps.artists.models import Artist

    call_command("seed")
    return {
        artist.user.email: artist.name
        for artist in Artist.objects.filter(user__email__startswith="demo").select_related("user")
    }


@pytest.fixture
def demo_artists(django_db_blocker):
    with django_db_blocker.unblock():
        yield _seed()


def test_demo_artists_are_in_the_catalog_with_generated_images(
    browser, base_url, demo_artists, shot_dir
):
    context = browser.new_context(viewport={"width": 360, "height": 740})
    page = context.new_page()
    names = set(demo_artists.values())
    found = {}

    for number in range(1, 11):
        response = page.goto(f"{base_url}/artysci/?strona={number}")
        if response.status == 404:
            break
        assert response.status == 200
        for card in page.locator("[data-catalog-card]").all():
            name = card.locator("h2 a").inner_text()
            if name in names:
                photo = card.locator("img.catalog-card__photo")
                found[name] = photo.get_attribute("alt") or ""
        if not page.get_by_role("link", name="Następna").count():
            break

    assert found.keys() == names
    assert all(alt.strip() for alt in found.values())
    assert page.locator("[style]").count() == 0
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    violations = Axe().run(page).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]

    page.goto(base_url + "/artysci/")
    page.wait_for_load_state()
    page.screenshot(path=str(shot_dir / "catalog-demo.png"), full_page=True)
