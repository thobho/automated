"""The synthetic demo artists of `manage.py seed` in the public catalog (E12/US-12.7).

Runs on a 360 px phone, walks the catalog and checks that every demo artist is listed with a
generated, person-free image and non-empty alternative text.

The fixture seeds only the demo artists (`demo.seed_demo_artists()`), never the whole
`manage.py seed`: the database is shared with the other browser tests, and the full seed also
publishes placeholder terms and privacy policy, which would send every user created later to the
re-acceptance page ("Zmiany w dokumentach"). The command itself is covered by the unit tests.
Afterwards the fixture withdraws the demo pages it published, so the other catalog tests (which
count results, e.g. "Znaleziono 1 artystę" in łódzkie) see the catalog as before. The accounts
stay because artist statements are immutable; demo artists that were already published (a dev
database after `make seed`) are left as they were.
"""

import pytest
from axe_playwright_python.sync_playwright import Axe


def _acceptance_documents():
    from apps.trust.models import LegalDocument

    kinds = (LegalDocument.Kind.TERMS, LegalDocument.Kind.PRIVACY)
    return sorted(LegalDocument.objects.filter(kind__in=kinds).values_list("pk", flat=True))


def _published_demo_artists() -> set[int]:
    from apps.artists import demo
    from apps.artists.models import PublicationStatus

    published = PublicationStatus.PUBLISHED
    return {a.pk for a in demo.demo_artists() if a.publication_status == published}


def _seed() -> tuple[dict[str, str], set[int]]:
    """Seed the demo artists; returns {e-mail: name} and the ids this fixture published."""
    from apps.artists import demo
    from apps.artists.models import PublicationStatus
    from apps.profiles import publication
    from apps.trust import services as trust
    from apps.trust.models import LegalDocument

    # The demo artists make these two statements before publishing; the full seed would publish
    # placeholder wordings first. Same pattern as the other fixtures (publish only if missing).
    for kind in (LegalDocument.Kind.CHILD_PROTECTION, LegalDocument.Kind.MATERIAL_RIGHTS):
        if trust.current(kind) is None:
            trust.publish(kind, "Treść testowa", material=False)
    before = _acceptance_documents()
    published_before = _published_demo_artists()
    demo.seed_demo_artists()
    for artist in demo.demo_artists():
        # Withdrawn by an earlier run of this fixture (the seed keeps a withdrawal): republish.
        if artist.publication_status == PublicationStatus.WITHDRAWN:
            publication.publish(artist, notify_email=False)
    assert _acceptance_documents() == before, "seeding must not gate other users"
    names = {artist.user.email: artist.name for artist in demo.demo_artists()}
    return names, _published_demo_artists() - published_before


@pytest.fixture
def demo_artists(django_db_blocker):
    from apps.artists.models import Artist
    from apps.profiles import publication

    with django_db_blocker.unblock():
        names, ours = _seed()
        try:
            yield names
        finally:
            for artist in Artist.objects.filter(pk__in=ours):
                publication.withdraw(artist)


def test_demo_artists_are_in_the_catalog_with_generated_images(
    browser, base_url, demo_artists, shot_dir
):
    context = browser.new_context(viewport={"width": 360, "height": 740})
    page = context.new_page()
    names = set(demo_artists.values())
    found = {}
    loaded = {}
    first_card = None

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
                # The cards load lazily: scroll to it and check that the poster really decodes.
                loaded[name] = _image_loads(photo)
                if first_card is None:
                    card.screenshot(path=str(shot_dir / "catalog-demo-card.png"))
                    first_card = name
        if not page.get_by_role("link", name="Następna").count():
            break

    assert found.keys() == names
    assert all(alt.strip() for alt in found.values())
    assert all(loaded.values()), [name for name, ok in loaded.items() if not ok]
    assert page.locator("[style]").count() == 0
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    violations = Axe().run(page).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]

    # Full page with every lazy image loaded, so the screenshot shows the posters.
    page.goto(base_url + "/artysci/")
    for photo in page.locator("img.catalog-card__photo").all():
        _image_loads(photo)
    page.screenshot(path=str(shot_dir / "catalog-demo.png"), full_page=True)
    context.close()


def _image_loads(photo) -> bool:
    photo.scroll_into_view_if_needed()
    photo.page.wait_for_function("img => img.complete", arg=photo.element_handle())
    return photo.evaluate("img => img.naturalWidth > 0")
