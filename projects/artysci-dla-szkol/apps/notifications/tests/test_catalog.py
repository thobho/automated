"""Notification catalog (US-7.1): the table, the loader checks, `notify`, every template."""

import logging
import re
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urlsplit

import pytest
from django.core import mail

from apps.core.testing import deliver_outbox
from apps.notifications import catalog, services
from apps.notifications.catalog import CatalogError, Entry, OptOut, Recipient
from apps.notifications.models import Kind, OutboxEmail
from apps.notifications.rendering import EmailRenderError

ADDRESS = "odbiorca@example.invalid"
CTA = "http://testserver/panel/"

# The 17 rows of docs/STORIES.md US-7.1: number -> (kind, recipient, opt-out rule).
TABLE = {
    1: ("login_code", "any", "never"),
    2: ("institution_verified", "institution", "never"),
    3: ("profile_status", "artist", "never"),
    4: ("profile_published", "artist", "never"),
    5: ("new_inquiry", "artist", "never"),
    6: ("inquiry_reminder", "artist", "never"),
    7: ("offer_received", "institution", "never"),
    8: ("offer_accepted", "both", "never"),
    9: ("other_artist_chosen", "artist", "never"),
    10: ("inquiry_expired", "both", "never"),
    11: ("cancelled", "other_party", "never"),
    12: ("performance_check", "both", "never"),
    13: ("thread_message", "other_party", "yes"),
    14: ("notice_match", "artist", "yes: immediately / daily / off"),
    15: ("notice_offer", "institution", "yes: immediately / daily"),
    16: ("notice_no_offers", "institution", "never"),
    17: ("moderation_decision", "content_author", "never"),
}


def numbered():
    return {e.number: e for e in catalog.CATALOG.values() if e.number is not None}


def test_catalog_has_the_17_rows_of_the_story_table():
    rows = numbered()
    assert len(rows) == 17
    for number, (kind, recipient, opt_out) in TABLE.items():
        entry = rows[number]
        assert (entry.kind, entry.recipient.value, entry.opt_out.value) == (
            kind,
            recipient,
            opt_out,
        ), number


def test_every_kind_is_in_the_catalog_and_system_messages_have_no_number():
    assert set(catalog.CATALOG) == set(Kind.values)
    system = {e.kind for e in catalog.CATALOG.values() if e.number is None}
    assert system == {"email_change", "email_change_notice", "insurance_expired"}


def test_thread_messages_are_grouped_and_nothing_else():
    assert [e.kind for e in catalog.CATALOG.values() if e.grouped] == ["thread_message"]


def test_channels_are_only_email_and_in_app():
    for entry in catalog.CATALOG.values():
        assert entry.channels and set(entry.channels) <= {"email", "in_app"}


def entry(**changes):
    values = dict(
        kind=Kind.NEW_INQUIRY,
        number=5,
        recipient=Recipient.ARTIST,
        opt_out=OptOut.NEVER,
        template="notifications/email/new_inquiry",
        subject="Temat",
        cta_label="Przycisk",
    )
    return Entry(**{**values, **changes})


@pytest.mark.parametrize("channel", ["sms", "push", "EMAIL", ""])
def test_a_channel_other_than_email_or_in_app_is_rejected_on_load(channel):
    with pytest.raises(CatalogError, match="channel"):
        catalog.build_catalog([entry(channels=("email", channel))])


def test_loader_rejects_duplicates_unknown_kinds_and_missing_kinds():
    with pytest.raises(CatalogError, match="twice"):
        catalog.build_catalog([entry(), entry()])
    with pytest.raises(CatalogError, match="not a notification kind"):
        catalog.build_catalog([entry(kind="newsletter")])
    with pytest.raises(CatalogError, match="without a catalog entry"):
        catalog.build_catalog([entry()])
    with pytest.raises(CatalogError, match="at least one channel"):
        catalog.build_catalog([entry(channels=())])


# --- notify ----------------------------------------------------------------------------------


@pytest.mark.django_db
def test_notify_unknown_kind_raises_and_queues_nothing():
    with pytest.raises(services.UnknownNotification):
        services.notify("newsletter", "x:1", ADDRESS, {"cta_url": CTA})
    assert OutboxEmail.objects.count() == 0


@pytest.mark.django_db
def test_notify_bad_context_raises_and_queues_nothing():
    with pytest.raises(EmailRenderError):
        services.notify(Kind.NEW_INQUIRY, "x:2", ADDRESS, {})
    assert OutboxEmail.objects.count() == 0


@pytest.mark.django_db
def test_notify_queues_one_email_per_event_with_the_catalog_defaults():
    first = services.notify(Kind.NEW_INQUIRY, "new_inquiry:1", ADDRESS, {"cta_url": CTA})
    again = services.notify(Kind.NEW_INQUIRY, "new_inquiry:1", ADDRESS, {"cta_url": CTA})
    assert first is not None and again is None
    assert OutboxEmail.objects.count() == 1
    assert first.kind == "new_inquiry" and first.subject == "Nowe zapytanie"
    deliver_outbox()
    (message,) = mail.outbox
    assert message.subject == "Nowe zapytanie" and message.to == [ADDRESS]
    assert len(message.alternatives) == 1


@pytest.mark.django_db
def test_context_can_override_the_subject():
    sent = services.notify(
        Kind.NEW_INQUIRY, "new_inquiry:2", ADDRESS, {"cta_url": CTA, "subject": "Inny temat"}
    )
    assert sent.subject == "Inny temat"


@pytest.mark.django_db
def test_no_log_line_has_the_address(caplog):
    with caplog.at_level(logging.DEBUG):
        services.notify(Kind.NEW_INQUIRY, "new_inquiry:3", ADDRESS, {"cta_url": CTA})
        services.notify(Kind.NEW_INQUIRY, "new_inquiry:3", ADDRESS, {"cta_url": CTA})
        deliver_outbox()
    assert ADDRESS not in caplog.text and "odbiorca" not in caplog.text


# --- templates -------------------------------------------------------------------------------

SAMPLE = {
    "cta_url": CTA,
    "code": "123456",
    "minutes": 15,
    "preview": "Krótki podgląd wiadomości.",
    "valid_until": date(2026, 1, 5),
}


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.tags = [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if tag == "a":
            self.links.append(dict(attrs).get("href"))


@pytest.mark.django_db
@pytest.mark.parametrize("variant", [False, True])
@pytest.mark.parametrize("kind", sorted(catalog.CATALOG))
def test_every_template_renders_text_and_html_with_one_main_link(kind, variant):
    from apps.notifications.rendering import render_email

    item = catalog.get(kind)
    context = {
        **SAMPLE,
        "subject": str(item.subject),
        "cta_label": str(item.cta_label),
        "needs_attention": variant,
        "withdrawn": variant,
    }
    subject, text, html = render_email(item.template, context)
    assert subject and "Dzień dobry," in text and "Dzień dobry," in html
    assert '<html lang="pl">' in html
    page = Links()
    page.feed(html)
    assert page.links == [CTA]
    assert re.findall(r"https?://\S+", text) == [CTA]
    assert not set(page.tags) & {"img", "link", "script", "iframe", "style", "video", "audio"}
    for body in (text, html):
        hosts = {urlsplit(u).netloc for u in re.findall(r"https?://[^\s\"'<>]+", body)}
        assert hosts == {"testserver"}
        assert "Serwis Artyści dla szkół" in body
