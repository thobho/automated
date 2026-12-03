"""Home page (US-12.3) in a real browser at 360 px and 1440 px: hero, both audience sections, the
three steps and the teaser (6 of 8 seeded artists) without sideways overflow; at 1440 px the main
button is visible without scrolling; no serious axe violation; the menu anchors land on the
sections and the main button opens the catalog. Synthetic data (`example.invalid`), removed
afterwards."""

import uuid

import pytest
from axe_playwright_python.sync_playwright import Axe


def _seed(tag: str) -> list[int]:
    from datetime import timedelta

    from django.utils import timezone

    from apps.accounts.tests.conftest import make_artist
    from apps.artists.models import Artist, PublicationStatus
    from apps.catalog.models import CatalogEntry

    users = []
    for number in range(8):  # more than the teaser shows
        user = make_artist(f"e2e-home-{tag}-{number}@example.invalid")
        artist = Artist.objects.get(user=user)
        artist.name = f"Teatr Domowy {tag} {number}"
        artist.slug = f"teatr-domowy-{tag}-{number}"
        artist.publication_status = PublicationStatus.PUBLISHED
        artist.save()
        CatalogEntry.objects.create(
            artist=artist,
            slug=artist.slug,
            name=artist.name,
            artist_type="theatre",
            voivodeships=["mazowieckie"],
            age_groups=["kindergarten"],
            published_at=timezone.now() - timedelta(minutes=number),
        )
        users.append(user.pk)
    return users


@pytest.fixture
def eight_artists(django_db_blocker):
    from django.contrib.auth import get_user_model

    from apps.catalog.models import CatalogEntry

    tag = uuid.uuid4().hex[:8]
    with django_db_blocker.unblock():
        users = _seed(tag)
    yield tag
    with django_db_blocker.unblock():
        CatalogEntry.objects.filter(artist__user__in=users).delete()
        get_user_model().objects.filter(pk__in=users).delete()


def _serious(page):
    violations = Axe().run(page).response["violations"]
    return [
        f"{v['id']}: {v['help']} {[n['target'] for n in v['nodes']]}"
        for v in violations
        if v["impact"] in ("critical", "serious")
    ]


@pytest.mark.parametrize("width,height", [(360, 740), (1440, 900)])
def test_home_page_at_both_widths(browser, base_url, shot_dir, eight_artists, width, height):
    context = browser.new_context(viewport={"width": width, "height": height})
    page = context.new_page()
    assert page.goto(base_url + "/").status == 200
    main = page.locator("main")

    hero = main.get_by_role("heading", level=1)
    assert hero.is_visible()
    assert "szkolne wydarzenia" in hero.inner_text()
    for name in ("Dla szkół i przedszkoli", "Dla artystów", "Jak to działa", "Artyści w katalogu"):
        assert main.get_by_role("heading", level=2, name=name).is_visible(), name
    assert main.locator("#dla-szkol .home-benefits > li").count() == 3
    assert main.locator("#dla-artystow .home-benefits > li").count() == 3
    assert main.locator(".home-steps__item").count() == 3
    assert main.locator("[data-home-artist]").count() == 6
    assert page.locator("[style]").count() == 0

    scroll_width = page.evaluate("document.documentElement.scrollWidth")
    assert scroll_width <= width, f"horizontal overflow at {width} px: {scroll_width}"
    # no element sticks out of the viewport either (overflow hidden by a parent would not show)
    wide = page.evaluate(
        "w => [...document.querySelectorAll('main *')]"
        ".filter(e => e.getBoundingClientRect().right > w + 1).map(e => e.className)",
        width,
    )
    assert not wide, wide

    primary = main.get_by_role("link", name="Przeglądaj artystów").first
    if width == 1440:
        box = primary.bounding_box()
        assert box and box["y"] + box["height"] <= height, box  # above the fold, no scrolling

    assert not _serious(page)
    page.screenshot(path=str(shot_dir / f"home-{width}.png"), full_page=True)
    page.screenshot(path=str(shot_dir / f"home-{width}-fold.png"))
    context.close()


def test_menu_anchors_and_main_button(browser, base_url, eight_artists):
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    page.goto(base_url + "/")
    menu = page.get_by_role("navigation", name="Menu główne")

    menu.get_by_role("link", name="Dla artystów").click()
    page.wait_for_url("**/#dla-artystow")
    section = page.locator("#dla-artystow")
    assert section.evaluate("e => e.getBoundingClientRect().top < window.innerHeight")
    assert section.get_by_role("link", name="Zarejestruj się jako artysta").is_visible()

    menu.get_by_role("link", name="Dla szkół").click()
    page.wait_for_url("**/#dla-szkol")

    page.locator("[data-home-primary]").click()
    page.wait_for_load_state()
    assert page.url.endswith("/artysci/")
    context.close()
