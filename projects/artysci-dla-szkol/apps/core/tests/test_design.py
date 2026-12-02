"""Design system (US-12.1, D143): WCAG AA contrast of the documented colour pairs, tokens used
consistently, the local font, the stylesheets in base.html (not on the artist page) and the
DEBUG-only component page."""

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from django.conf import settings
from django.template.loader import render_to_string

from apps.core import design

STATIC = Path(settings.BASE_DIR) / "static"
FONTS = STATIC / "vendor" / "fonts" / "atkinson-hyperlegible-next"
# Stylesheets that must take every colour from the tokens (the artist page themes are separate).
TOKEN_USERS = [
    "core/base.css",
    "core/components.css",
    "core/styleguide.css",
    "catalog/catalog.css",
    "inquiries/compare.css",
]


def _css(name: str) -> str:
    return re.sub(r"/\*.*?\*/", "", (STATIC / name).read_text(), flags=re.S)


# --- contrast -------------------------------------------------------------------------------


def test_contrast_ratio_reference_values():
    assert design.contrast_ratio("#000000", "#ffffff") == pytest.approx(21.0)
    assert design.contrast_ratio("#ffffff", "#000000") == pytest.approx(21.0)
    assert design.contrast_ratio("#777777", "#777777") == pytest.approx(1.0)
    # WebAIM: #767676 on white is 4.54:1, the lightest grey that passes AA.
    assert design.contrast_ratio("#767676", "#ffffff") == pytest.approx(4.54, abs=0.01)


def test_every_documented_pair_meets_wcag_aa():
    report = design.contrast_report()
    assert len(report) == len(design.PAIRS) >= 25
    failing = [
        f"{c.pair.foreground} on {c.pair.background}: {c.ratio} < {c.pair.minimum}"
        for c in report
        if not c.passes
    ]
    assert not failing


def test_text_pairs_need_4_5_and_ui_pairs_3():
    assert {p.minimum for p in design.PAIRS} == {design.TEXT, design.LARGE}
    assert design.TEXT == 4.5 and design.LARGE == 3.0
    borders = {(p.foreground, p.background) for p in design.PAIRS if p.minimum == design.LARGE}
    assert ("border", "bg") in borders and ("focus", "bg") in borders


def test_report_catches_a_failing_pair():
    tokens = dict(design.colour_tokens())
    tokens["ink-muted"] = "#999999"  # 2.85:1 on white
    by_pair = {(c.pair.foreground, c.pair.background): c for c in design.contrast_report(tokens)}
    assert not by_pair[("ink-muted", "bg")].passes
    assert by_pair[("ink", "bg")].passes


def test_ratio_is_rounded_down():
    tokens = dict(design.colour_tokens(), ink="#767676")
    ink_on_bg = next(c for c in design.contrast_report(tokens) if c.pair.foreground == "ink")
    assert ink_on_bg.ratio == 4.54


def test_colour_tokens_parse_hex_values(tmp_path):
    css = tmp_path / "tokens.css"
    css.write_text(":root {\n --color-ink: #1B2430;\n --space-1: .25rem;\n --color-bg:#FFFFFF;\n}")
    assert design.colour_tokens(css) == {"ink": "#1b2430", "bg": "#ffffff"}


# --- tokens used consistently ---------------------------------------------------------------


@pytest.mark.parametrize("name", TOKEN_USERS)
def test_stylesheets_use_tokens_not_raw_colours(name):
    css = _css(name)
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b", css), "raw hex colour, use a --color-* token"
    assert not re.findall(r"\brgba?\(\s*\d", css), "raw rgb colour, use a --color-* token"


@pytest.mark.parametrize("name", TOKEN_USERS)
def test_every_custom_property_used_is_defined(name):
    defined = set(re.findall(r"--([a-z0-9-]+)\s*:", _css("core/tokens.css")))
    used = set(re.findall(r"var\(--([a-z0-9-]+)", _css(name)))
    assert used, name
    assert used <= defined, used - defined


def test_documented_pairs_name_existing_tokens():
    tokens = design.colour_tokens()
    for pair in design.PAIRS:
        assert pair.foreground in tokens and pair.background in tokens, pair


# --- font (D11) -----------------------------------------------------------------------------


def test_font_is_local_woff2_with_swap_and_licence():
    css = _css("core/tokens.css")
    faces = re.findall(r"@font-face\s*{(.*?)}", css, flags=re.S)
    assert faces
    weights = set()
    for face in faces:
        assert "font-display: swap" in face
        url = re.search(r'url\("([^"]+)"\)', face).group(1)
        assert not url.startswith(("http:", "https:", "//"))
        assert url.endswith(".woff2")
        assert (STATIC / "core" / url).resolve().is_file(), url
        weights.add(re.search(r"font-weight:\s*(\d+)", face).group(1))
    assert weights == {"400", "700", "800"}  # two text weights plus one display weight
    licence = (FONTS / "OFL.txt").read_text()
    assert "SIL Open Font License" in licence
    assert (FONTS / "VERSION").is_file()


def test_font_files_are_woff2():
    files = sorted(FONTS.glob("*.woff2"))
    assert len(files) == 6
    for path in files:
        assert path.read_bytes()[:4] == b"wOF2", path.name


# --- base.html and the artist page ----------------------------------------------------------


class _Links(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.stylesheets, self.styled = [], []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "link" and attrs.get("rel") == "stylesheet":
            self.stylesheets.append(attrs["href"])
        if "style" in attrs:
            self.styled.append(tag)


SHELL_SHEETS = ["/static/core/tokens.css", "/static/core/shell.css"]
DESIGN_SHEETS = [*SHELL_SHEETS, "/static/core/base.css", "/static/core/components.css"]


@pytest.mark.django_db
def test_base_links_the_design_stylesheets_in_order(client):
    links = _Links(client.get("/").content.decode())
    assert links.stylesheets[:4] == DESIGN_SHEETS


def test_artist_page_gets_only_the_site_shell_from_the_design_system():
    """The artist page keeps its own themes (T33); it shares only the header and footer
    (US-12.2)."""
    from apps.profiles.tests.test_page import full_content

    html = render_to_string("profiles/page.html", {"content": full_content()})
    links = _Links(html)
    assert links.stylesheets == [
        *SHELL_SHEETS,
        "/static/profiles/themes.css",
        "/static/profiles/page.css",
    ]
    assert "atkinson" not in html  # no font preload there: the shell's font loads only if used


# --- component page -------------------------------------------------------------------------

COMPONENTS = [
    'class="button"',
    "button--secondary",
    "button--text",
    "button--danger",
    "button--sm",
    "button--lg",
    "disabled>",
    'aria-busy="true"',
    'class="field__label"',
    'class="field__hint"',
    'class="field__error"',
    'class="input"',
    'class="textarea"',
    'class="select"',
    'aria-invalid="true"',
    'type="checkbox"',
    'type="radio"',
    'class="card"',
    "card--raised",
    "card--muted",
    "alert--info",
    "alert--success",
    "alert--warning",
    "alert--error",
    "badge--accent",
    "badge--secondary",
    "badge--success",
    "badge--warning",
    "badge--danger",
    'class="table"',
    'class="pagination"',
    'aria-current="page"',
    'class="empty-state"',
    'class="steps"',
    "steps__item--done",
    'aria-current="step"',
    'class="breadcrumb"',
    "text-display",
]


@pytest.mark.django_db
def test_styleguide_is_404_without_debug(client, settings):
    settings.DEBUG = False
    assert client.get("/_styleguide/").status_code == 404


@pytest.mark.django_db
def test_styleguide_is_404_with_production_settings(client, settings, monkeypatch):
    """The DEBUG value config.settings.prod really loads with (False, from hosted.py)."""
    import importlib
    import sys

    from config.tests.test_settings import PROD_VARS

    for name, value in PROD_VARS.items():
        monkeypatch.setenv(name, value)
    for name in ("config.settings.prod", "config.settings.hosted"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    prod = importlib.import_module("config.settings.prod")
    assert prod.DEBUG is False
    settings.DEBUG = prod.DEBUG
    assert client.get("/_styleguide/").status_code == 404


@pytest.mark.django_db
def test_styleguide_shows_every_component_in_debug(client, settings):
    settings.DEBUG = True
    response = client.get("/_styleguide/")
    assert response.status_code == 200
    html = response.content.decode()
    missing = [c for c in COMPONENTS if c not in html]
    assert not missing
    assert html.count('class="sg-section') >= 13
    assert 'content="noindex, nofollow"' in html
    assert "no-cache" in response["Cache-Control"]


@pytest.mark.django_db
def test_styleguide_lists_every_contrast_pair(client, settings):
    settings.DEBUG = True
    html = client.get("/_styleguide/").content.decode()
    table = html.split('id="sg-contrast"', 1)[1].split("</table>", 1)[0]
    assert table.count("<tr>") == len(design.PAIRS) + 1  # header row
    assert "za niski" not in table


@pytest.mark.django_db
def test_styleguide_needs_no_inline_style_or_script(client, settings):
    settings.DEBUG = True
    response = client.get("/_styleguide/")
    html = response.content.decode()
    assert "unsafe-inline" not in response["Content-Security-Policy"]
    for tag in re.findall(r"<script\b[^>]*>", html):
        assert "src=" in tag, f"inline script without src: {tag}"
    assert "<style" not in html
    assert not _Links(html).styled
    assert "/static/core/styleguide.css" in _Links(html).stylesheets


@pytest.mark.django_db
def test_styleguide_rejects_post(client, settings):
    settings.DEBUG = True
    assert client.post("/_styleguide/").status_code == 405
