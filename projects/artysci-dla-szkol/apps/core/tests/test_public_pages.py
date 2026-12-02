"""Public pages in the new look (US-12.4): 404 and 403 pages, the filter panel, field errors."""

import pytest
from django.test import Client, override_settings

pytestmark = pytest.mark.django_db


@override_settings(DEBUG=False)
def test_404_page_has_the_shell_and_a_way_home():
    reply = Client().get("/nie-ma-takiej-strony/")
    html = reply.content.decode()
    assert reply.status_code == 404
    assert "Nie znaleziono strony" in html
    assert 'class="site-header"' in html and 'href="/"' in html
    assert "csrf" not in html.lower()  # every 404 looks the same: no per-request token


def test_catalog_filters_are_a_details_panel_open_by_default():
    html = Client().get("/artysci/").content.decode()
    assert "<details" in html and "data-filter-panel" in html and " open>" in html
    assert 'class="input"' in html and 'class="select"' in html


def test_catalog_empty_results_show_the_notice_path():
    html = Client().get("/artysci/", {"q": "zzzniematakiego"}).content.decode()
    assert "empty-state" in html
    assert "Opublikuj ogłoszenie" in html


def test_login_error_is_tied_to_the_field():
    html = Client().post("/logowanie/", {"email": "zly"}).content.decode()
    assert 'aria-describedby="email-error"' in html
    assert 'id="email-error"' in html and "field__error" in html
