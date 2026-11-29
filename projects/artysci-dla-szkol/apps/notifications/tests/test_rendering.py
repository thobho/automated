"""Shared e-mail layout (US-7.2): one Polish layout, one main button, no remote assets."""

import logging
import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urlsplit

import pytest
from django.core import mail

from apps.core.testing import deliver_outbox
from apps.notifications import services
from apps.notifications.models import Kind, OutboxEmail
from apps.notifications.rendering import EmailRenderError, preview, render_email

CTA = "http://testserver/logowanie/link/?t=abc-DEF_123&next=%2Fkonto%2F"
ADDRESS = "odbiorca@example.invalid"
CODE = "482913"


class Collect(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.tags = [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag == "a":
            self.links.append(dict(attrs).get("href"))


def login_context(**extra):
    return {
        "subject": "Logowanie do serwisu",
        "cta_url": CTA,
        "cta_label": "Zaloguj się",
        "code": CODE,
        "minutes": 15,
        **extra,
    }


def render(prefix="accounts/email/login", **extra):
    return render_email(prefix, login_context(**extra))


def test_html_has_exactly_one_link_equal_to_cta_url():
    _, _, html = render()
    page = Collect()
    page.feed(html)
    assert page.links == [CTA]  # not rewritten (D29)


def test_text_has_the_same_single_link_and_the_code():
    subject, text, _ = render()
    assert subject == "Logowanie do serwisu"
    assert re.findall(r"https?://\S+", text) == [CTA]
    assert CODE in text and "Dzień dobry," in text


@pytest.mark.parametrize(
    "prefix,extra",
    [
        ("accounts/email/login", {}),
        ("accounts/email/email_change", {}),
        ("accounts/email/email_change_notice", {}),
        ("trust/email/insurance_expired", {"valid_until": date(2026, 1, 5)}),
    ],
)
def test_no_remote_assets_and_only_the_service_origin(prefix, extra):
    _, text, html = render(prefix, **extra)
    page = Collect()
    page.feed(html)
    tags = {tag for tag, _ in page.tags}
    assert not tags & {"img", "link", "script", "iframe", "style", "video", "audio", "source"}
    assert not any("src" in attrs for _, attrs in page.tags)
    origin = urlsplit(CTA).netloc
    for body in (text, html):
        hosts = {urlsplit(u).netloc for u in re.findall(r"https?://[^\s\"'<>]+", body)}
        assert hosts == {origin}
    assert '<html lang="pl">' in html and "Dzień dobry," in html
    assert "Serwis Artyści dla szkół" in text and "Serwis Artyści dla szkół" in html


@pytest.mark.django_db
def test_missing_or_bad_cta_raises_and_nothing_is_queued():
    for bad in ({"cta_url": ""}, {"cta_url": None}, {"cta_url": "/konto/"}, {"cta_url": "x"}):
        with pytest.raises(EmailRenderError):
            render(**bad)
    context = login_context()
    del context["cta_url"]
    with pytest.raises(EmailRenderError):
        render_email("accounts/email/login", context)
    context = login_context()
    del context["cta_label"]
    with pytest.raises(EmailRenderError):
        render_email("accounts/email/login", context)
    assert OutboxEmail.objects.count() == 0


def test_javascript_link_is_refused():
    with pytest.raises(EmailRenderError):
        render(cta_url="javascript:alert(1)")


def test_context_values_are_escaped_in_html_only():
    _, text, html = render(code="<b>1</b>")
    assert "&lt;b&gt;1&lt;/b&gt;" in html and "<b>1</b>" not in html
    assert "<b>1</b>" in text  # plain text is not HTML


def test_subject_is_one_line():
    subject, _, _ = render(subject="Temat\nz\r\nłamaniem")
    assert "\n" not in subject and "\r" not in subject


# --- preview ---------------------------------------------------------------------------------


def test_preview_cuts_500_characters_to_200_with_an_ellipsis_on_a_word_boundary():
    text = " ".join(["słowo"] * 100)[:500]
    result = preview(text)
    assert len(result) <= 200 and result.endswith("…")
    assert text.startswith(result[:-1]) and text[len(result) - 1] == " "


def test_preview_cuts_one_long_word():
    result = preview("a" * 500)
    assert len(result) == 200 and result.endswith("…")


def test_preview_keeps_a_short_text():
    text = "x" * 150
    assert preview(text) == text
    assert preview("x" * 200) == "x" * 200
    assert len(preview("x " * 120)) <= 200


# --- outbox: HTML alternative ----------------------------------------------------------------


@pytest.mark.django_db
def test_outbox_sends_text_first_and_html_as_alternative_then_clears_both(caplog):
    subject, text, html = render()
    with caplog.at_level(logging.DEBUG):
        entry = services.queue_email("t:1", Kind.LOGIN_CODE, ADDRESS, subject, text, html)
        assert entry.html_body == html
        assert deliver_outbox() == 1
    (message,) = mail.outbox
    assert message.body == text
    assert [(a.content, a.mimetype) for a in message.alternatives] == [(html, "text/html")]
    entry.refresh_from_db()
    assert (entry.subject, entry.body, entry.html_body) == ("", "", "")
    assert entry.status == OutboxEmail.Status.SENT
    logged = caplog.text
    for secret in (ADDRESS, CODE, CTA, "abc-DEF_123"):
        assert secret not in logged


@pytest.mark.django_db
def test_text_only_email_has_no_alternative():
    services.queue_email("t:2", Kind.INSURANCE_EXPIRED, ADDRESS, "Temat", "Treść")
    deliver_outbox()
    assert mail.outbox[0].alternatives == []


@pytest.mark.django_db
def test_admin_log_does_not_expose_html_body():
    from apps.notifications.admin import FIELDS

    assert "html_body" not in FIELDS and "body" not in FIELDS
