"""The artist inbox (US-5.3): scope, order, filter, pagination, unread, read once, no contacts."""

from datetime import timedelta

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse
from django.utils import timezone

from apps.institutions.models import Institution
from apps.profiles import publication
from apps.profiles.tests.test_publication import make_ready
from apps.trust import services as trust

from .. import services
from ..models import Inquiry, InquiryRecipient, InquiryStatus, RecipientStatus
from .conftest import logged_in

pytestmark = pytest.mark.django_db


@pytest.fixture
def artists(artist):
    more = [
        publication.publish(make_ready(f"drugi{i}@example.invalid", f"Teatr Drugi {i}"))
        for i in (1, 2)
    ]
    chosen = [artist, *more]
    for a in chosen:
        trust.record_acceptance(a.user, ["terms", "privacy"])
    return chosen


def make_inquiry(member, chosen, *, sent=True, minutes_ago=0, institution=None, **over):
    sent_at = timezone.now() - timedelta(minutes=minutes_ago)
    inquiry = Inquiry.objects.create(
        institution=institution or member.institution,
        author=member.user,
        status=InquiryStatus.NEW if sent else InquiryStatus.DRAFT,
        date_kind=over.pop("date_kind", "flexible"),
        place=over.pop("place", "Szkoła Rola, Wrocław"),
        children_count=over.pop("children_count", 25),
        sent_at=sent_at if sent else None,
        **over,
    )
    for a in chosen:
        InquiryRecipient.objects.create(inquiry=inquiry, artist=a)
    return inquiry


def inbox_url(**query):
    url = reverse("inquiries:inbox")
    return url + ("?" + "&".join(f"{k}={v}" for k, v in query.items()) if query else "")


def test_scope_order_and_default_status(member, artists):
    mine = artists[0]
    first = make_inquiry(member, [mine], minutes_ago=30)
    second = make_inquiry(member, [mine], minutes_ago=10)
    third = make_inquiry(member, [mine], minutes_ago=20)
    make_inquiry(member, [mine], sent=False)  # a draft naming the artist
    make_inquiry(member, [artists[1]])  # someone else's
    page = services.inbox_for(mine.user)
    assert [r.inquiry_id for r in page.object_list] == [second.pk, third.pk, first.pk]
    assert {r.status for r in page.object_list} == {RecipientStatus.NEW}
    html = logged_in(mine.user).get(inbox_url()).content.decode()
    assert html.count('class="inquiry-row') == 3
    assert "nowe" in html


def test_artist_count_shown_only_above_one(member, artists):
    many = make_inquiry(member, artists, minutes_ago=1)
    single = make_inquiry(member, [artists[0]], minutes_ago=2)
    rows = {r.inquiry_id: r.artist_count for r in services.inbox_for(artists[0].user).object_list}
    assert rows == {many.pk: 3, single.pk: 1}
    html = logged_in(artists[0].user).get(inbox_url()).content.decode()
    assert html.count("wysłane do 3 artystów") == 1
    assert "wysłane do 1" not in html


def test_verification_badge(member, artists):
    verified = Institution.objects.create(
        institution_type="primary_school",
        name="Szkoła Zweryfikowana",
        locality="Opole",
        voivodeship="opolskie",
        verification_status="verified",
    )
    make_inquiry(member, [artists[0]], minutes_ago=1, institution=verified)
    make_inquiry(member, [artists[0]], minutes_ago=2)
    html = logged_in(artists[0].user).get(inbox_url()).content.decode()
    assert html.count("Placówka zweryfikowana") == 1
    assert html.count("Placówka niezweryfikowana") == 1


def test_flexible_date_and_place_shown(member, artists):
    make_inquiry(member, [artists[0]], place="Aula w Kobierzycach")
    html = logged_in(artists[0].user).get(inbox_url()).content.decode()
    assert "elastycznie" in html and "Aula w Kobierzycach" in html and "25" in html


def test_unread_mark_count_and_read_once(member, artists):
    user = artists[0].user
    inquiry = make_inquiry(member, [artists[0]])
    make_inquiry(member, [artists[0]], sent=False)
    client = logged_in(user)
    html = client.get(inbox_url()).content.decode()
    assert "Nieprzeczytane" in html
    assert 'id="inbox-unread"' in html and "(1 nowe)" in html
    assert services.unread_count(user) == 1
    detail = client.get(reverse("inquiries:received", args=[inquiry.pk]))
    assert detail.status_code == 200
    row = InquiryRecipient.objects.get(inquiry=inquiry)
    first = row.read_at
    assert first is not None
    html = client.get(inbox_url()).content.decode()
    assert "Nieprzeczytane" not in html and 'id="inbox-unread"' not in html
    assert services.unread_count(user) == 0
    client.get(reverse("inquiries:received", args=[inquiry.pk]))
    row.refresh_from_db()
    assert row.read_at == first


def test_unread_count_none_without_artist(member):
    assert services.unread_count(member.user) is None
    html = logged_in(member.user).get("/").content.decode()
    assert "inbox-link" not in html


def test_foreign_inquiry_is_404_and_read_at_unchanged(member, artists):
    inquiry = make_inquiry(member, [artists[0]])
    response = logged_in(artists[1].user).get(reverse("inquiries:received", args=[inquiry.pk]))
    assert response.status_code == 404
    assert InquiryRecipient.objects.get(inquiry=inquiry).read_at is None


def test_draft_detail_is_404_and_stays_unread(member, artists):
    inquiry = make_inquiry(member, [artists[0]], sent=False)
    response = logged_in(artists[0].user).get(reverse("inquiries:received", args=[inquiry.pk]))
    assert response.status_code == 404
    assert InquiryRecipient.objects.get(inquiry=inquiry).read_at is None


def test_other_roles_are_refused(member, artists, client):
    assert client.get(inbox_url()).status_code == 302
    assert logged_in(member.user).get(inbox_url()).status_code == 403


def test_pagination_and_status_filter(member, artists):
    mine = artists[0]
    for i in range(25):
        make_inquiry(member, [mine], minutes_ago=i)
    client = logged_in(mine.user)
    assert client.get(inbox_url()).content.decode().count('class="inquiry-row') == 20
    assert client.get(inbox_url(page=2)).content.decode().count('class="inquiry-row') == 5
    InquiryRecipient.objects.filter(artist=mine).update(status=RecipientStatus.DECLINED)
    one = InquiryRecipient.objects.filter(artist=mine).first()
    one.status = RecipientStatus.NEW
    one.save()
    html = client.get(inbox_url(status="new")).content.decode()
    assert html.count('class="inquiry-row') == 1
    assert "Brak zapytań" not in html
    assert services.inbox_for(mine.user, status="nonsense").paginator.count == 25


def test_empty_state(artists):
    html = logged_in(artists[0].user).get(inbox_url()).content.decode()
    assert "Nie masz jeszcze żadnych zapytań" in html
    html = logged_in(artists[0].user).get(inbox_url(status="declined")).content.decode()
    assert "Brak zapytań o tym statusie" in html


def test_constant_number_of_queries(member, artists, django_assert_max_num_queries):
    """Request overhead (session, user, role, terms, nav count) is fixed; the rows add nothing."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    client = logged_in(artists[0].user)
    make_inquiry(member, artists, minutes_ago=99)
    with CaptureQueriesContext(connection) as one:
        client.get(inbox_url())
    for i in range(19):
        make_inquiry(member, artists, minutes_ago=i)
    with django_assert_max_num_queries(len(one.captured_queries)):
        response = client.get(inbox_url())
    assert response.content.decode().count('class="inquiry-row') == 20


def test_no_institution_contact_on_inbox_or_detail(member, artists):
    # The institution side has no phone field (Institution / InstitutionMember / User): the name
    # and the e-mail are the member's only contact data, so both must stay hidden (US-5.5).
    member.user.full_name = "Anna Kontaktowa"
    member.user.save(update_fields=["full_name"])
    inquiry = make_inquiry(member, [artists[0]])
    client = logged_in(artists[0].user)
    for path in (inbox_url(), reverse("inquiries:received", args=[inquiry.pk])):
        response = client.get(path)
        assert response.status_code == 200
        html = response.content.decode()
        assert member.institution.name in html  # the row/detail is really rendered
        assert member.user.email not in html
        assert "Anna Kontaktowa" not in html and "Kontaktowa" not in html
        assert "mailto:" not in html and "tel:" not in html


def test_detail_shows_status_and_badge(member, artists):
    inquiry = make_inquiry(member, artists[:2])
    html = (
        logged_in(artists[0].user)
        .get(reverse("inquiries:received", args=[inquiry.pk]))
        .content.decode()
    )
    assert "Status: nowe" in html
    assert "Placówka niezweryfikowana" in html
    assert "dostało 2 artystów" in html


@pytest.mark.django_db(transaction=True)
def test_migration_0003_defaults_existing_rows(member, artists):
    """Run 0003 on a recipient row that existed before it: status becomes `new`, read_at NULL."""
    before = [("inquiries", "0002_sent_at_and_new_status")]
    after = [("inquiries", "0003_recipient_status_and_read_at")]
    executor = MigrationExecutor(connection)
    executor.migrate(before)
    try:
        old = executor.loader.project_state(before).apps
        OldInquiry = old.get_model("inquiries", "Inquiry")
        OldRecipient = old.get_model("inquiries", "InquiryRecipient")
        assert "status" not in {f.name for f in OldRecipient._meta.get_fields()}
        inquiry = OldInquiry.objects.create(
            institution_id=member.institution_id,
            author_id=member.user_id,
            status="new",
            date_kind="flexible",
            place="Szkoła Rola, Wrocław",
            children_count=25,
            sent_at=timezone.now(),
        )
        recipient = OldRecipient.objects.create(inquiry_id=inquiry.pk, artist_id=artists[0].pk)
    finally:
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())
    new = MigrationExecutor(connection).loader.project_state(after).apps
    migrated = new.get_model("inquiries", "InquiryRecipient").objects.get(pk=recipient.pk)
    assert migrated.status == "new"
    assert migrated.read_at is None
