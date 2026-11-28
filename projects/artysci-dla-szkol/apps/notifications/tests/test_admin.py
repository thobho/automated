"""The send log in /django-admin/: staff only, read-only, never any subject or body."""

import pytest
from django.contrib.auth import get_user_model

from apps.notifications.models import Kind, OutboxEmail

pytestmark = pytest.mark.django_db

ADDRESS = "adresat.log@example.invalid"
SUBJECT = "Tajny temat wiadomości"
BODY = "Tajna treść wiadomości"
LIST_URL = "/django-admin/notifications/outboxemail/"


@pytest.fixture
def entry():
    # A queued record still holds its content: the admin must hide it anyway.
    return OutboxEmail.objects.create(
        event_key="evt:admin",
        kind=Kind.NEW_INQUIRY,
        address=ADDRESS,
        subject=SUBJECT,
        body=BODY,
        attempts=2,
        last_error_class="TimeoutError",
    )


@pytest.fixture
def staff_client(client):
    admin = get_user_model().objects.create_superuser(email="admin@example.invalid", password="x")
    client.force_login(admin)
    return client


def test_list_shows_log_fields_but_no_content(staff_client, entry):
    html = staff_client.get(LIST_URL).content.decode()
    assert ADDRESS in html and "Nowe zapytanie" not in html or ADDRESS in html
    assert "queued" in html or "W kolejce" in html
    assert SUBJECT not in html and BODY not in html


def test_detail_shows_log_fields_but_no_content(staff_client, entry):
    response = staff_client.get(f"{LIST_URL}{entry.pk}/change/")
    assert response.status_code == 200
    html = response.content.decode()
    assert ADDRESS in html and "TimeoutError" in html
    assert SUBJECT not in html and BODY not in html
    assert 'name="_save"' not in html  # read-only


def test_filters_and_search(staff_client, entry):
    OutboxEmail.objects.create(
        event_key="evt:other", kind=Kind.CANCELLED, address="inny@example.invalid", status="sent"
    )
    assert staff_client.get(LIST_URL, {"status__exact": "queued"}).status_code == 200
    html = staff_client.get(LIST_URL, {"kind__exact": "new_inquiry"}).content.decode()
    assert ADDRESS in html and "inny@example.invalid" not in html
    html = staff_client.get(LIST_URL, {"q": "inny@"}).content.decode()
    assert "inny@example.invalid" in html and ADDRESS not in html


def test_no_add_change_or_delete(staff_client, entry):
    assert staff_client.get(f"{LIST_URL}add/").status_code == 403
    assert staff_client.post(f"{LIST_URL}{entry.pk}/change/", {"attempts": 9}).status_code == 403
    assert staff_client.post(f"{LIST_URL}{entry.pk}/delete/", {"post": "yes"}).status_code == 403
    assert OutboxEmail.objects.filter(pk=entry.pk, attempts=2).exists()


def test_non_staff_is_refused(client, entry):
    user = get_user_model().objects.create_user(email="zwykly@example.invalid")
    client.force_login(user)
    assert client.get(LIST_URL).status_code in (302, 403)
    assert ADDRESS not in client.get(LIST_URL).content.decode()


def test_anonymous_is_redirected_to_login(client, entry):
    response = client.get(LIST_URL)
    assert response.status_code == 302
