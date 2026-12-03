"""Visual gate (US-12.8): six key pages (home, catalog, login, one wizard step, the inquiry form,
the artist inbox) at 360 and 1440 px. Each one is saved as a full-page screenshot in
`<E2E_SCREENSHOT_DIR>/visual/` (the CI job `visual` uploads that folder as `screens-<sha>`) and
fails on horizontal overflow or a critical axe violation, naming the page. Synthetic data
(`example.invalid`) in the live database the server uses, removed afterwards."""

import contextlib
import uuid

import pytest
from axe_playwright_python.sync_playwright import Axe

WIDTHS = [360, 1440]
ANONYMOUS = [
    ("home", "/"),
    ("catalog", "/artysci/"),
    ("login", "/logowanie/"),
    ("inquiry-form", None),  # needs the seeded artist's slug
]
SIGNED_IN = [
    ("wizard-step", "/artysta/profil/dane/"),
    ("artist-inbox", "/panel/zapytania/"),
]


def check_page(page, name: str, width: int, out_dir) -> None:
    """Screenshot first (the reviewer wants to see a failing page too), then judge it."""
    out_dir.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(out_dir / f"{name}-{width}.png"), full_page=True)
    scroll_width = page.evaluate("document.documentElement.scrollWidth")
    assert scroll_width <= width, (
        f"{name}: horizontal overflow at {width} px (width {scroll_width})"
    )
    violations = Axe().run(page).response["violations"]
    bad = [
        f"{v['id']}: {[n['target'] for n in v['nodes']]}"
        for v in violations
        if v["impact"] == "critical"
    ]
    assert not bad, f"{name} at {width} px: critical axe violations {bad}"


def _seed():
    from django.conf import settings
    from django.test import Client
    from django.utils import timezone

    from apps.accounts.tests.conftest import make_institution_member
    from apps.inquiries.models import Inquiry, InquiryRecipient, InquiryStatus
    from apps.institutions.models import InstitutionMember
    from apps.profiles import publication
    from apps.profiles.tests.test_publication import make_ready
    from apps.trust import services as trust

    # Letters only: random digits in the name can read as a phone number and block publishing (D9).
    tag = "".join(chr(97 + int(c, 16)) for c in uuid.uuid4().hex[:8])
    artist = publication.publish(make_ready(f"e2e-vis-{tag}@example.invalid", f"Zespol{tag}"))
    school = make_institution_member(f"e2e-vis-szkola-{tag}@example.invalid")
    member = InstitutionMember.objects.get(user=school)
    member.institution.name = f"Szkola Wizualna {tag}"
    member.institution.save()
    required = [kind for kind in ("terms", "privacy") if trust.current(kind) is not None]
    if required:
        trust.record_acceptance(artist.user, required)
    inquiry = Inquiry.objects.create(
        institution=member.institution,
        author=school,
        status=InquiryStatus.NEW,
        date_kind="flexible",
        place="Aula Wizualna",
        children_count=22,
        sent_at=timezone.now(),
    )
    InquiryRecipient.objects.create(inquiry=inquiry, artist=artist)
    client = Client()
    client.force_login(artist.user)
    return {
        "slug": artist.slug,
        "cookie": (
            settings.SESSION_COOKIE_NAME,
            client.cookies[settings.SESSION_COOKIE_NAME].value,
        ),
        "users": [artist.user, school],
    }


@pytest.fixture(scope="module")
def seeded(django_db_blocker):
    from django.db.models import ProtectedError

    with django_db_blocker.unblock():
        data = _seed()
        try:
            yield data
        finally:
            for user in data["users"]:
                with contextlib.suppress(ProtectedError):
                    user.delete()


def _page(browser, base_url, width, cookie=None):
    context = browser.new_context(viewport={"width": width, "height": 900}, has_touch=width < 768)
    if cookie:
        host = base_url.split("://", 1)[1].split("/")[0].split(":")[0]
        context.add_cookies([{"name": cookie[0], "value": cookie[1], "domain": host, "path": "/"}])
    return context, context.new_page()


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize(("name", "path"), ANONYMOUS + SIGNED_IN)
def test_key_page(browser, base_url, seeded, shot_dir, width, name, path):
    signed_in = (name, path) in SIGNED_IN
    if name == "inquiry-form":
        path = f"/zapytania/nowe/{seeded['slug']}/"
    context, page = _page(browser, base_url, width, seeded["cookie"] if signed_in else None)
    assert page.goto(base_url + path).status == 200
    assert page.url == base_url + path, f"{name}: redirected to {page.url}"
    check_page(page, name, width, shot_dir / "visual")
    context.close()


def test_overflowing_fixture_fails_and_names_the_page(browser, shot_dir):
    context = browser.new_context(viewport={"width": 360, "height": 740})
    page = context.new_page()
    page.set_content(
        "<!doctype html><html lang='pl'><head><title>x</title></head><body><main>"
        "<h1>Za szeroka strona</h1><div style='width:800px;height:20px;background:#ccc'></div>"
        "</main></body></html>"
    )
    with pytest.raises(AssertionError, match=r"overflow-fixture: horizontal overflow at 360 px"):
        check_page(page, "overflow-fixture", 360, shot_dir / "visual-fixture")
    context.close()
