"""Account e-mails go through the notification outbox (US-7.2): one e-mail per event, no leaks."""

import logging
import re

import pytest
from django.core import mail

from apps.accounts import services
from apps.accounts.models import EmailChangeRequest
from apps.core.testing import deliver_outbox
from apps.notifications import services as notifications
from apps.notifications.models import Kind, OutboxEmail

from .conftest import EMAIL, IP, LINK_BASE

pytestmark = pytest.mark.django_db

NEW = "nowy.adres@example.invalid"


def test_login_email_is_in_the_outbox_with_a_stable_key_and_both_bodies(user, clock):
    assert services.send_login_email(user.pk, LINK_BASE)
    entry = OutboxEmail.objects.get()
    assert entry.kind == Kind.LOGIN_CODE and entry.user_id == user.pk
    assert re.fullmatch(r"login:\d+", entry.event_key) and entry.html_body
    deliver_outbox()
    (message,) = mail.outbox
    ((html, _),) = [(a.content, a.mimetype) for a in message.alternatives]
    link = re.search(r"https?://\S+", message.body).group(0)
    assert html.count(link.replace("&", "&amp;")) == 1
    assert len(re.findall(r"https?://", message.body)) == 1


def test_same_challenge_twice_sends_one_email_a_new_challenge_sends_another(user, clock):
    services.send_login_email(user.pk, LINK_BASE)
    challenge = OutboxEmail.objects.get().event_key
    # A retry of the same event: the key is taken, nothing new is queued.
    assert notifications.queue_email(challenge, Kind.LOGIN_CODE, user, "x", "y") is None
    deliver_outbox()
    assert len(mail.outbox) == 1
    services.send_login_email(user.pk, LINK_BASE)  # a new challenge
    deliver_outbox()
    assert len(mail.outbox) == 2 and OutboxEmail.objects.count() == 2


def test_failed_render_rolls_the_challenge_back(user, clock, monkeypatch):
    from apps.accounts.models import LoginChallenge

    def boom(*args, **kwargs):
        raise RuntimeError("render failed")

    monkeypatch.setattr("apps.notifications.rendering.render_email", boom)
    with pytest.raises(RuntimeError):
        services.send_login_email(user.pk, LINK_BASE)
    assert LoginChallenge.objects.count() == 0 and OutboxEmail.objects.count() == 0


def test_email_change_emails_have_stable_keys_and_repeat_sends_nothing(user, clock, queue):
    assert services.request_email_change(user, NEW, IP, link_base=LINK_BASE)
    change = EmailChangeRequest.objects.get()
    assert services.send_email_change_email(change.pk, LINK_BASE) is True
    keys = set(OutboxEmail.objects.values_list("event_key", flat=True))
    assert keys == {f"email_change:{change.pk}", f"email_change_notice:{change.pk}"}
    token_hash = EmailChangeRequest.objects.get().token_hash
    # A repeated job must not rotate the token (it would invalidate the e-mail already queued).
    assert services.send_email_change_email(change.pk, LINK_BASE) is False
    assert EmailChangeRequest.objects.get().token_hash == token_hash
    deliver_outbox()
    assert sorted(m.to[0] for m in mail.outbox) == [EMAIL, NEW]
    for message in mail.outbox:
        assert message.alternatives and len(re.findall(r"https?://", message.body)) == 1


def test_sent_records_hold_no_content_and_logs_hold_no_address_code_or_link(user, clock, caplog):
    with caplog.at_level(logging.DEBUG):
        services.send_login_email(user.pk, LINK_BASE)
        body_before = OutboxEmail.objects.get().body
        deliver_outbox()
    code = re.search(r"^(\d{6})$", body_before, re.M).group(1)
    link = re.search(r"https?://\S+", body_before).group(0)
    entry = OutboxEmail.objects.get()
    assert (entry.subject, entry.body, entry.html_body) == ("", "", "")
    for secret in (EMAIL, code, link, link.split("t=")[1].split("&")[0]):
        assert secret not in caplog.text
