"""The artist wizard and panel in the new look (US-12.5) in a real browser at 360 and 1440 px: the
wizard overview and its steps, the preview with the editor, the missing-items checklist and the
inbox. Each screen: no sideways overflow, no critical or serious axe violation, a screenshot for
the reviewer. An upload over the size limit shows its error next to the upload area.
Synthetic data (`example.invalid`) in the live database the server uses, removed afterwards."""

import contextlib
import uuid

import pytest
from axe_playwright_python.sync_playwright import Axe

WIDTHS = [360, 1440]
SCREENS = [
    ("wizard", "/artysta/kreator/"),
    ("basics", "/artysta/profil/dane/"),
    ("offers", "/artysta/profil/oferty/"),
    ("offer-new", "/artysta/profil/oferty/nowa/"),
    ("statements", "/artysta/profil/oswiadczenia/"),
    ("materials", "/artysta/profil/materialy/"),
    ("questionnaire", "/artysta/profil/kwestionariusz/"),
    ("import", "/artysta/profil/import/"),
    ("generation", "/artysta/profil/generowanie/"),
    ("gaps", "/artysta/profil/braki/"),
    ("preview", "/panel/podglad/"),
    ("inbox", "/panel/zapytania/"),
]


def _seed():
    from django.conf import settings
    from django.test import Client
    from django.utils import timezone

    from apps.accounts.tests.conftest import make_institution_member
    from apps.artists.models import ArtistAudience, ArtistVoivodeship, MaterialKind, ScanStatus
    from apps.inquiries.models import Inquiry, InquiryRecipient, InquiryStatus
    from apps.institutions.models import InstitutionMember
    from apps.profiles import pages
    from apps.profiles.generator_components import COMPONENTS
    from apps.profiles.tests.factories import (
        PASSED_REPORT,
        add_material,
        make_seed_artist,
        valid_profile,
    )
    from apps.quality import services as quality
    from apps.quality.models import Generation
    from apps.trust import services as trust

    tag = uuid.uuid4().hex[:8]
    artist = make_seed_artist(f"e2e-panel-{tag}@example.invalid")
    # Basics are complete only with a region and an audience; later steps redirect until then.
    ArtistVoivodeship.objects.create(artist=artist, voivodeship="dolnoslaskie")
    ArtistAudience.objects.create(artist=artist, audience="kindergarten")
    trust.accept_pending(artist.user, [d.id for d in trust.pending_acceptances(artist.user)])
    add_material(
        artist,
        MaterialKind.LINK,
        provider="youtube",
        video_id="abcdefghijk",
        canonical_url="https://www.youtube.com/watch?v=abcdefghijk",
        title="Zapis spektaklu",
    )
    add_material(
        artist,
        MaterialKind.PDF,
        original_name="opis-spektaklu.pdf",
        status=ScanStatus.REJECTED,
        storage_key=f"private/e2e/{tag}.pdf",
    )
    add_material(
        artist,
        MaterialKind.PHOTO,
        original_name="scena.jpg",
        status=ScanStatus.PENDING,
        storage_key=f"private/e2e/{tag}.jpg",
    )
    gaps = [{"code": "no_max_audience", "message": "Brak liczby widzów"}]
    record = quality.start_generation(artist, Generation.Trigger.MANUAL, COMPONENTS)
    record = quality.finish_generation(
        record, valid_profile(gaps=gaps), [], 0, Generation.Status.READY, report=PASSED_REPORT
    )
    pages.record_generated(record)

    school = make_institution_member(f"e2e-panel-szkola-{tag}@example.invalid")
    member = InstitutionMember.objects.get(user=school)
    member.institution.name = f"Szkoła Podstawowa nr {tag}"
    member.institution.save()
    now = timezone.now()
    for place, read in (("Aula Nieprzeczytana", None), ("Aula Przeczytana", now)):
        inquiry = Inquiry.objects.create(
            institution=member.institution,
            author=school,
            status=InquiryStatus.NEW,
            date_kind="flexible",
            place=place,
            children_count=22,
            sent_at=now,
        )
        InquiryRecipient.objects.create(inquiry=inquiry, artist=artist, read_at=read)
    client = Client()
    client.force_login(artist.user)
    return {
        "cookie": (
            settings.SESSION_COOKIE_NAME,
            client.cookies[settings.SESSION_COOKIE_NAME].value,
        ),
        "users": [artist.user, school],
    }


@pytest.fixture
def seeded(django_db_blocker):
    from django.db.models import ProtectedError

    with django_db_blocker.unblock():
        data = _seed()
        try:
            yield data["cookie"]
        finally:
            for user in data["users"]:
                with contextlib.suppress(ProtectedError):
                    user.delete()


def _open(browser, base_url, cookie, width):
    context = browser.new_context(viewport={"width": width, "height": 900}, has_touch=width < 768)
    host = base_url.split("://", 1)[1].split("/")[0].split(":")[0]
    context.add_cookies([{"name": cookie[0], "value": cookie[1], "domain": host, "path": "/"}])
    return context, context.new_page()


def _check(page, width, shot_dir, name):
    scroll_width = page.evaluate("document.documentElement.scrollWidth")
    assert scroll_width <= width, f"{name}: horizontal overflow at {width} px: {scroll_width}"
    assert page.locator("[style]").count() == 0, f"{name}: inline style attribute"
    violations = Axe().run(page).response["violations"]
    bad = [
        f"{v['id']}: {[n['target'] for n in v['nodes']]}"
        for v in violations
        if v["impact"] in ("critical", "serious")
    ]
    assert not bad, f"{name} at {width} px: {bad}"
    page.screenshot(path=str(shot_dir / f"panel-{name}-{width}.png"), full_page=True)


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize(("name", "path"), SCREENS)
def test_screen_fits_and_is_accessible(browser, base_url, seeded, shot_dir, width, name, path):
    context, page = _open(browser, base_url, seeded, width)
    assert page.goto(base_url + path).status == 200
    assert page.url == base_url + path, f"{name}: redirected to {page.url}"
    assert page.locator("h1").count() >= 1 or name == "preview"
    _check(page, width, shot_dir, name)
    context.close()


@pytest.mark.parametrize("width", WIDTHS)
def test_wizard_shows_steps_with_status_badges(browser, base_url, seeded, shot_dir, width):
    context, page = _open(browser, base_url, seeded, width)
    page.goto(base_url + "/artysta/kreator/")
    steps = page.locator(".wizard-steps > li")
    assert steps.count() >= 5
    assert page.locator(".wizard-steps .badge").count() >= 5
    assert page.locator("[data-completeness]").is_visible()
    context.close()


@pytest.mark.parametrize("width", WIDTHS)
def test_oversized_upload_error_sits_next_to_the_upload_area(
    browser, base_url, seeded, shot_dir, width
):
    context, page = _open(browser, base_url, seeded, width)
    page.goto(base_url + "/artysta/profil/materialy/")
    section = page.locator("[data-upload=photo]")
    form = section.locator("form[data-upload-check]")
    max_bytes = int(form.get_attribute("data-max-bytes"))
    form.locator("input[type=file]").set_input_files(
        files=[{"name": "ogromne.jpg", "mimeType": "image/jpeg", "buffer": b"0" * (max_bytes + 1)}]
    )
    form.get_by_role("button", name="Wyślij").click()
    message = section.locator("[data-upload-message]")
    message.wait_for(state="visible")
    assert "za duży" in message.inner_text()
    # The message is a sibling of the drop zone inside the same form, right under it.
    zone_box = form.locator(".upload__zone").bounding_box()
    message_box = message.bounding_box()
    assert 0 <= message_box["y"] - (zone_box["y"] + zone_box["height"]) < 48
    assert page.url.endswith("/artysta/profil/materialy/")  # nothing was sent
    _check(page, width, shot_dir, "materials-upload-error")
    context.close()


@pytest.mark.parametrize("width", WIDTHS)
def test_materials_list_has_status_badges_and_rejection_reason(
    browser, base_url, seeded, shot_dir, width
):
    context, page = _open(browser, base_url, seeded, width)
    page.goto(base_url + "/artysta/profil/materialy/")
    assert page.locator(".materials .badge[data-field=status]").count() == 3
    rejected = page.locator("li[data-status=rejected]")
    assert rejected.get_by_role("alert").is_visible()
    context.close()


@pytest.mark.parametrize("width", WIDTHS)
def test_gaps_checklist_and_inbox_unread_state(browser, base_url, seeded, shot_dir, width):
    context, page = _open(browser, base_url, seeded, width)
    page.goto(base_url + "/artysta/profil/braki/")
    assert page.locator(".gap-tasks > li").count() >= 1
    page.goto(base_url + "/panel/zapytania/")
    assert page.locator(".inquiry-row").count() == 2
    assert page.locator(".inquiry-row.unread .badge", has_text="Nieprzeczytane").count() == 1
    context.close()


@pytest.mark.parametrize("width", WIDTHS)
def test_preview_editor_is_styled_and_marks_locked_fields(
    browser, base_url, seeded, shot_dir, width
):
    context, page = _open(browser, base_url, seeded, width)
    page.goto(base_url + "/panel/podglad/")
    field = page.locator("[data-path=about]")
    field.get_by_label("Tekst „O artyście”").fill("Nowy opis artysty")
    field.get_by_role("button", name="Zapisz").click()
    page.wait_for_selector("[data-version='2']")
    locked = page.locator("[data-path=about]")
    assert locked.get_attribute("data-locked") == "true"
    assert locked.locator(".editor__lock").is_visible()
    assert page.locator(".editor__versions table").is_visible()
    _check(page, width, shot_dir, "preview-edited")
    context.close()
