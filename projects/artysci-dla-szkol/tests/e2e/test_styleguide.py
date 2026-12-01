"""Component page of the design system (US-12.1, D143) in a real browser: every component is
rendered with the local font, axe finds no critical or serious violation, no horizontal
overflow at 360 px, focus is visible, and screenshots at 360 and 1440 px for the reviewer.
The CI e2e job runs with config.settings.dev (DEBUG on), where the page exists."""

import pytest
from axe_playwright_python.sync_playwright import Axe

PATH = "/_styleguide/"
SECTIONS = [
    "Kolory",
    "Typografia",
    "Przyciski",
    "Pola formularzy",
    "Pola wyboru",
    "Karty",
    "Komunikaty",
    "Odznaki",
    "Tabele",
    "Paginacja",
    "Pusty stan",
    "Kroki kreatora",
    "Okruszki",
]


@pytest.mark.parametrize("width", [360, 1440])
def test_styleguide_renders_every_component(browser, base_url, shot_dir, width):
    context = browser.new_context(viewport={"width": width, "height": 900})
    page = context.new_page()
    response = page.goto(base_url + PATH)
    assert response.status == 200
    page.evaluate("document.fonts.ready")

    headings = page.locator("h2").all_inner_texts()
    assert [h.strip() for h in headings] == SECTIONS

    # The stylesheets are applied: the local font, the sunflower main button, teal links.
    font = page.evaluate("getComputedStyle(document.body).fontFamily")
    assert font.startswith('"Atkinson Hyperlegible Next"')
    assert page.evaluate("document.fonts.check('700 18px \"Atkinson Hyperlegible Next\"')")
    primary = page.locator("button.button", has_text="Wyślij zapytanie")
    assert primary.evaluate("e => getComputedStyle(e).backgroundColor") == "rgb(242, 178, 51)"
    assert page.locator("button.button[disabled]").count() == 2
    assert page.locator("button.button[aria-busy='true']").count() == 2
    assert page.locator("#sg-contrast tbody tr").count() >= 25
    assert page.locator("#sg-contrast .badge--danger").count() == 0

    scroll_width = page.evaluate("document.documentElement.scrollWidth")
    assert scroll_width <= width, f"horizontal overflow at {width} px: {scroll_width}"

    page.screenshot(path=str(shot_dir / f"styleguide-{width}.png"), full_page=True)
    context.close()


def test_styleguide_axe_has_no_critical_or_serious_violation(page, base_url):
    page.goto(base_url + PATH)
    results = Axe().run(page)
    bad = [v for v in results.response["violations"] if v["impact"] in ("critical", "serious")]
    assert not bad, [f"{v['id']}: {v['help']} {[n['target'] for n in v['nodes']]}" for v in bad]


def test_keyboard_focus_is_visible(page, base_url, shot_dir):
    page.goto(base_url + PATH)
    button = page.locator("button.button", has_text="Wyślij zapytanie")
    button.focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")  # keyboard focus, so :focus-visible applies
    style = button.evaluate(
        "e => { const s = getComputedStyle(e);"
        " return [s.outlineStyle, parseFloat(s.outlineWidth), s.outlineColor]; }"
    )
    assert style == ["solid", 3.0, "rgb(31, 79, 138)"]
    page.locator("#sg-buttons").screenshot(path=str(shot_dir / "styleguide-focus.png"))


def test_error_field_is_announced(page, base_url):
    page.goto(base_url + PATH)
    email = page.get_by_label("E-mail kontaktowy")
    assert email.get_attribute("aria-invalid") == "true"
    assert "Wpisz pełny adres e-mail" in email.evaluate(
        "e => document.getElementById(e.getAttribute('aria-describedby')).textContent"
    )
