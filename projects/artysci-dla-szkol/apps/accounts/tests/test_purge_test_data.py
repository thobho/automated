"""`purge_test_data` (T79, #285): patterns, protected accounts, idempotence, dry run, prod."""

from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.accounts import testdata
from apps.artists.models import Artist, ArtistType, PublicationStatus
from apps.inquiries.models import DateKind, Inquiry, InquiryRecipient
from apps.institutions.models import (
    Institution,
    InstitutionMember,
    InstitutionType,
    MemberFunction,
)

pytestmark = pytest.mark.django_db

User = get_user_model()

REMOVED = [
    "e2e-inbox-ab12@example.invalid",
    "e2e-send-szkola-ab12@example.invalid",
    "limit4@example.invalid",
    "n6@example.invalid",
    "fake-00001@example.invalid",
]
KEPT = [
    "artysta01@example.invalid",
    "szkola01@example.invalid",
    "demo03@example.invalid",
    "testset-teatr-lalek@example.invalid",
    "admin@example.invalid",
    "nowa.placowka@example.invalid",
    "new@example.invalid",
    "n@example.invalid",
    "someone@e2e-x.example.invalid",
    "e2e-real@example.com",
]


def _user(email):
    return User.objects.create(email=email)


def _artist(user, slug):
    return Artist.objects.create(
        user=user,
        name=f"Artysta {slug}",
        slug=slug,
        artist_type=ArtistType.values[0],
        publication_status=PublicationStatus.PUBLISHED,
    )


def _institution(user, name):
    institution = Institution.objects.create(
        institution_type=InstitutionType.values[0],
        name=name,
        locality="Kraków",
        voivodeship="malopolskie",
    )
    InstitutionMember.objects.create(
        user=user, institution=institution, function=MemberFunction.values[0]
    )
    return institution


def _inquiry(institution, author, artist):
    inquiry = Inquiry.objects.create(
        institution=institution,
        author=author,
        date_kind=DateKind.values[0],
        place="Szkoła",
        children_count=20,
    )
    InquiryRecipient.objects.create(inquiry=inquiry, artist=artist)
    return inquiry


@pytest.fixture
def data():
    for email in REMOVED + KEPT:
        _user(email)
    e2e_artist = _artist(User.objects.get(email=REMOVED[0]), "e2e-artist")
    _artist(User.objects.get(email="artysta01@example.invalid"), "artysta-seed")
    _artist(User.objects.get(email="demo03@example.invalid"), "demo-artist")
    e2e_school = _institution(User.objects.get(email=REMOVED[1]), "Teatr Terminów e2e")
    seed_school = _institution(User.objects.get(email="szkola01@example.invalid"), "Szkoła 1")
    _inquiry(e2e_school, User.objects.get(email=REMOVED[1]), e2e_artist)
    _inquiry(seed_school, User.objects.get(email="szkola01@example.invalid"), e2e_artist)
    return e2e_artist


def _emails():
    return set(User.objects.values_list("email", flat=True))


def test_purge_removes_only_test_accounts_and_their_rows(data):
    report = testdata.purge_test_data()

    assert _emails() == set(KEPT)
    assert set(Artist.objects.values_list("slug", flat=True)) == {"artysta-seed", "demo-artist"}
    assert Institution.objects.get().name == "Szkoła 1"
    # The seed school's own inquiry went with the test artist it was addressed to.
    assert not InquiryRecipient.objects.exists()
    assert report.users == 4 and report.fake_users == 1 and report.institutions == 1
    assert report.catalog_rows is not None


def test_second_run_deletes_nothing(data):
    testdata.purge_test_data()
    before = (_emails(), Artist.objects.count(), Institution.objects.count())

    report = testdata.purge_test_data()

    assert (report.users, report.fake_users, report.institutions) == (0, 0, 0)
    assert (_emails(), Artist.objects.count(), Institution.objects.count()) == before


def test_dry_run_prints_counts_and_deletes_nothing(data):
    before = _emails()
    out = StringIO()

    call_command("purge_test_data", "--dry-run", stdout=out)

    assert _emails() == before
    assert "Would delete 4 test users" in out.getvalue()
    assert Artist.objects.filter(slug="e2e-artist").exists()


def test_command_prints_counts(data):
    out = StringIO()

    call_command("purge_test_data", stdout=out)

    assert "Deleted 4 test users (1 with an artist page, 1 institutions), 1 fake users" in (
        out.getvalue()
    )
    assert "Catalog rebuilt:" in out.getvalue()


def test_protected_accounts_never_match_even_if_a_pattern_would():
    for email in ("limit-admin@example.invalid", "artysta01@example.invalid"):
        _user(email)
    # `limit*` matches the first address, so only the explicit rule could save it: it does not.
    assert set(testdata.leftover_users().values_list("email", flat=True)) == {
        "limit-admin@example.invalid"
    }
    assert not testdata.leftover_users().filter(email__startswith="artysta").exists()


def test_refuses_under_prod_settings(monkeypatch, data):
    monkeypatch.setenv("DJANGO_SETTINGS_MODULE", "config.settings.prod")

    with pytest.raises(CommandError, match="prod"):
        call_command("purge_test_data")

    assert set(REMOVED) <= _emails()
