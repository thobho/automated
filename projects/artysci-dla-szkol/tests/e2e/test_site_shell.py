"""Site shell (US-12.2) in a real browser: at 360 px the menu starts collapsed and opens with one
tap, nothing overflows sideways, the skip link is the first tab stop and every menu item shows a
focus ring; at 1440 px the menu is inline. axe on the home page, catalog and login. A logged-in
artist with 2 unread inquiries sees the count and logs out with a POST. Screenshots for the
reviewer. Synthetic data (`example.invalid`)."""

import uuid

import pytest
from axe_playwright_python.sync_playwright import Axe

PUBLIC_PAGES = ["/", "/artysci/", "/logowanie/"]
FOCUS = (
    "e => { const s = getComputedStyle(e); return [s.outlineStyle, parseFloat(s.outlineWidth)]; }"
)
FOCUSED = "[document.activeElement.className, document.activeElement.textContent]"


def _menu(page):
    return page.get_by_role("navigation", name="Menu główne")


def _open(browser, base_url, path, width):
    context = browser.new_context(viewport={"width": width, "height": 800}, has_touch=width < 768)
    page = context.new_page()
    response = page.goto(base_url + path)
    assert response.status == 200
    return context, page


def _no_overflow(page, width):
    scroll_width = page.evaluate("document.documentElement.scrollWidth")
    assert scroll_width <= width, f"horizontal overflow at {width} px: {scroll_width}"


def _serious(page):
    violations = Axe().run(page).response["violations"]
    return [
        f"{v['id']}: {v['help']} {[n['target'] for n in v['nodes']]}"
        for v in violations
        if v["impact"] in ("critical", "serious")
    ]


@pytest.mark.parametrize("path", PUBLIC_PAGES)
def test_phone_menu_collapsed_opens_with_one_tap(browser, base_url, shot_dir, path):
    context, page = _open(browser, base_url, path, 360)
    toggle = page.get_by_role("button", name="Menu")
    menu = page.get_by_role("navigation", name="Menu główne")

    assert toggle.is_visible()
    assert toggle.get_attribute("aria-expanded") == "false"
    assert not menu.is_visible()
    _no_overflow(page, 360)
    assert not _serious(page)

    toggle.tap()  # one tap on a touch screen
    assert toggle.get_attribute("aria-expanded") == "true"
    assert menu.is_visible()
    for name in ("Katalog", "Dla szkół", "Dla artystów", "Zaloguj"):
        assert menu.get_by_role("link", name=name).is_visible()
    _no_overflow(page, 360)
    assert not _serious(page)
    slug = path.strip("/") or "home"
    page.screenshot(path=str(shot_dir / f"shell-360-{slug}-open.png"), full_page=True)

    page.keyboard.press("Escape")
    assert toggle.get_attribute("aria-expanded") == "false"
    assert not menu.is_visible()
    context.close()


@pytest.mark.parametrize("path", PUBLIC_PAGES)
def test_desktop_menu_is_inline(browser, base_url, shot_dir, path):
    context, page = _open(browser, base_url, path, 1440)
    assert not page.get_by_role("button", name="Menu").is_visible()
    menu = page.get_by_role("navigation", name="Menu główne")
    for name in ("Katalog", "Dla szkół", "Dla artystów", "Zaloguj"):
        assert menu.get_by_role("link", name=name).is_visible()
    _no_overflow(page, 1440)
    assert not _serious(page)
    slug = path.strip("/") or "home"
    page.screenshot(path=str(shot_dir / f"shell-1440-{slug}.png"), full_page=True)
    context.close()


def test_without_javascript_the_menu_is_always_shown(browser, base_url):
    context = browser.new_context(viewport={"width": 360, "height": 800}, java_script_enabled=False)
    page = context.new_page()
    page.goto(base_url + "/")
    assert not page.get_by_role("button", name="Menu").is_visible()
    assert _menu(page).get_by_role("link", name="Katalog").is_visible()
    _no_overflow(page, 360)
    context.close()


@pytest.mark.parametrize("width", [360, 1440])
def test_keyboard_skip_link_first_and_focus_rings(browser, base_url, shot_dir, width):
    context, page = _open(browser, base_url, "/artysci/", width)
    page.keyboard.press("Tab")
    assert page.evaluate(FOCUSED) == ["skip-link", "Przejdź do treści"]
    assert page.locator(".skip-link").evaluate(FOCUS) == ["solid", 3.0]
    assert page.locator(".skip-link").is_visible()

    page.keyboard.press("Tab")  # the wordmark
    assert page.evaluate("document.activeElement.className") == "wordmark"
    assert page.locator(".wordmark").evaluate(FOCUS) == ["solid", 3.0]
    if width == 360:
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.dataset.menuToggle") == ""
        page.keyboard.press("Enter")  # open the menu from the keyboard
    items = page.locator("#site-menu .site-nav__link")
    for i in range(items.count()):
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.classList.contains('site-nav__link')")
        assert items.nth(i).evaluate("e => e === document.activeElement")
        assert items.nth(i).evaluate(FOCUS) == ["solid", 3.0], items.nth(i).inner_text()
    page.locator(".site-header").screenshot(path=str(shot_dir / f"shell-{width}-focus.png"))

    # The skip link moves focus into the content.
    page.keyboard.press("Shift+Tab")
    page.goto(base_url + "/artysci/")
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.id") == "main"
    context.close()


def test_current_page_is_marked(browser, base_url):
    context, page = _open(browser, base_url, "/artysci/", 1440)
    current = page.locator(".site-header [aria-current='page']")
    assert current.count() == 1 and current.inner_text() == "Katalog"
    context.close()


# --- logged-in artist with 2 unread inquiries ---------------------------------------------------


def _seed():
    from django.utils import timezone

    from apps.accounts import services as accounts
    from apps.accounts.tests.conftest import make_institution_member
    from apps.inquiries.models import Inquiry, InquiryRecipient, InquiryStatus
    from apps.institutions.models import InstitutionMember
    from apps.profiles import publication
    from apps.profiles.tests.test_publication import make_ready
    from apps.trust import services as trust

    # Letters only: random digits in the name can read as a phone number and block publishing (D9).
    tag = "".join(chr(97 + int(c, 16)) for c in uuid.uuid4().hex[:8])
    artist = publication.publish(make_ready(f"e2e-shell-{tag}@example.invalid", f"Zespol{tag}"))
    school = make_institution_member(f"e2e-shell-szkola-{tag}@example.invalid")
    member = InstitutionMember.objects.get(user=school)
    required = [kind for kind in ("terms", "privacy") if trust.current(kind) is not None]
    if required:
        trust.record_acceptance(artist.user, required)
    now = timezone.now()
    for place in ("Aula A", "Aula B"):
        inquiry = Inquiry.objects.create(
            institution=member.institution,
            author=school,
            status=InquiryStatus.NEW,
            date_kind="flexible",
            place=place,
            children_count=20,
            sent_at=now,
        )
        InquiryRecipient.objects.create(inquiry=inquiry, artist=artist)
    _, token, _ = accounts.create_challenge(artist.user)
    return {"token": token}


@pytest.fixture
def artist_with_unread(django_db_blocker):
    with django_db_blocker.unblock():
        yield _seed()


def test_artist_sees_unread_count_and_logs_out_with_post(
    browser, base_url, artist_with_unread, shot_dir
):
    page = browser.new_context(viewport={"width": 360, "height": 800}).new_page()
    page.goto(f"{base_url}/logowanie/link/?t={artist_with_unread['token']}&next=/")
    page.locator("main").get_by_role("button").first.click()
    page.wait_for_load_state()
    assert page.url == base_url + "/", page.url

    toggle = page.get_by_role("button", name="Menu")
    assert toggle.locator(".site-header__toggle-count").inner_text() == "2"
    toggle.click()
    menu = page.get_by_role("navigation", name="Menu główne")
    inbox = menu.get_by_role("link", name="Zapytania (2 nowe)")
    assert inbox.is_visible()
    assert menu.get_by_role("link", name="Ustawienia konta").is_visible()
    assert menu.get_by_role("link", name="Zaloguj").count() == 0
    _no_overflow(page, 360)
    assert not _serious(page)
    page.screenshot(path=str(shot_dir / "shell-360-artist-open.png"), full_page=True)

    with page.expect_request(lambda r: r.url.endswith("/wyloguj/")) as logout:
        menu.get_by_role("button", name="Wyloguj").click()
    assert logout.value.method == "POST"
    page.wait_for_load_state()
    page.get_by_role("button", name="Menu").click()
    assert _menu(page).get_by_role("link", name="Zaloguj").is_visible()
    assert page.locator("#inbox-link").count() == 0
