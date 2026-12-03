"""Page quality standard in a real browser (T48, US-3.8): a held generation shows the neutral
„Profil czeka na przegląd” (no scores, quotes or reviewer text), and a page version made without a
passed standard cannot be published (the blocker links to the generation screen).

Cleanup: the fixture ends the artist's session afterwards. The seeded rows stay in the database,
as in test_generation.py: a `Generation` cannot be deleted (registry, D107) and protects its
artist. The data is synthetic (`example.invalid`, a fresh address per run)."""

import uuid

import pytest
from axe_playwright_python.sync_playwright import Axe

SECRET_QUOTE = "TAJNY-CYTAT-RECENZENTA"


def _seed():
    from django.conf import settings
    from django.test import Client

    from apps.artists.models import ArtistAudience, ArtistVoivodeship
    from apps.profiles import generation, pages
    from apps.profiles.tests.factories import make_seed_artist, valid_profile
    from apps.quality import services as quality
    from apps.quality.models import Generation
    from apps.trust import services as trust
    from apps.trust.models import LegalDocument

    tag = uuid.uuid4().hex[:8]
    artist = make_seed_artist(f"e2e-std-{tag}@example.invalid")
    ArtistVoivodeship.objects.create(artist=artist, voivodeship="dolnoslaskie")
    ArtistAudience.objects.create(artist=artist, audience="kindergarten")
    if trust.current(LegalDocument.Kind.CHILD_PROTECTION) is None:
        trust.publish(LegalDocument.Kind.CHILD_PROTECTION, "Treść testowa", material=False)
    trust.make_statement(artist, LegalDocument.Kind.CHILD_PROTECTION)
    # A version made before the standard existed: no standard result in its report.
    record = quality.start_generation(artist, Generation.Trigger.MANUAL, generation.COMPONENTS)
    pages.record_generated(
        quality.finish_generation(
            record, valid_profile(), [], 0, Generation.Status.READY, report={"ok": True}
        )
    )
    client = Client()
    client.force_login(artist.user)
    return artist, settings.SESSION_COOKIE_NAME, client.cookies[settings.SESSION_COOKIE_NAME].value


@pytest.fixture
def seeded(django_db_blocker):
    from django.contrib.sessions.models import Session

    with django_db_blocker.unblock():
        artist, cookie_name, cookie_value = _seed()
        try:
            yield artist, cookie_name, cookie_value
        finally:
            Session.objects.filter(session_key=cookie_value).delete()


def _hold(artist):
    from apps.profiles import generation
    from apps.quality import services as quality
    from apps.quality.models import Generation

    record = quality.start_generation(artist, Generation.Trigger.MANUAL, generation.COMPONENTS)
    report = {
        "ok": True,
        "standard": {
            "passed": False,
            "scores": {"ton": 2},
            "failed": [{"code": "score_ton", "reason": SECRET_QUOTE, "details": {}}],
            "problems": [{"dimension": "ton", "quote": SECRET_QUOTE, "explanation": SECRET_QUOTE}],
        },
    }
    quality.finish_generation(record, None, [], 0, Generation.Status.REVIEW, report=report)


def test_held_state_and_the_publication_blocker(
    browser, base_url, seeded, shot_dir, django_db_blocker
):
    artist, cookie_name, cookie_value = seeded
    context = browser.new_context()
    host = base_url.split("://", 1)[1].split("/")[0].split(":")[0]
    context.add_cookies([{"name": cookie_name, "value": cookie_value, "domain": host, "path": "/"}])
    page = context.new_page()

    # The old version has no passed standard: publication is blocked, the link goes to generation.
    assert page.goto(base_url + "/panel/publikacja/").status == 200
    blocker = page.locator("[data-blocker=standard]")
    assert blocker.is_visible() and "czeka na przegląd" in blocker.inner_text()
    assert page.get_by_role("button", name="Opublikuj", exact=True).count() == 0
    violations = Axe().run(page).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]
    page.screenshot(path=str(shot_dir / "standard-publication-blocked.png"), full_page=True)

    # A newer generation held by the reviewer: the artist sees the neutral state only.
    with django_db_blocker.unblock():
        _hold(artist)
    blocker.get_by_role("link").first.click()
    page.wait_for_load_state()
    assert page.url.endswith("/artysta/profil/generowanie/")
    assert page.get_by_text("Profil czeka na przegląd").first.is_visible()
    content = page.content()
    assert SECRET_QUOTE not in content and "score_ton" not in content
    violations = Axe().run(page).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]
    page.screenshot(path=str(shot_dir / "standard-held.png"), full_page=True)
