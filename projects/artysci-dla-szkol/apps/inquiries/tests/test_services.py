from datetime import date, timedelta

import pytest
from django.contrib.sessions.backends.db import SessionStore

from apps.inquiries import services
from apps.inquiries.models import Inquiry, InquiryRecipient

pytestmark = pytest.mark.django_db

TODAY = date(2026, 11, 29)


def values(**over):
    base = {
        "date_kind": "specific",
        "date_from": TODAY + timedelta(days=10),
        "date_to": None,
        "approx_hour": None,
        "place": "Szkoła, Wrocław",
        "children_count": 25,
        "age_group": "grades_0_3",
        "classes": "2a",
        "offer": None,
        "budget_pln": 800,
        "notes": "Aula na parterze",
    }
    return {**base, **over}


def errs(artist, **over):
    return services.rule_errors(values(**over), artist, now=TODAY)


def test_valid_values_have_no_errors(artist):
    assert errs(artist) == {}


def test_past_date_is_refused_but_today_is_fine(artist):
    assert "date_from" in errs(artist, date_from=TODAY - timedelta(days=1))
    assert errs(artist, date_from=TODAY) == {}


def test_range_start_in_the_past_and_end_before_start(artist):
    r = {"date_kind": "range"}
    assert "date_from" in errs(artist, **r, date_from=TODAY - timedelta(days=2), date_to=TODAY)
    start = TODAY + timedelta(days=5)
    assert "date_to" in errs(artist, **r, date_from=start, date_to=start - timedelta(days=1))
    assert errs(artist, **r, date_from=start, date_to=start) == {}


def test_range_needs_both_dates_and_flexible_none(artist):
    assert "date_to" in errs(artist, date_kind="range", date_to=None)
    assert errs(artist, date_kind="flexible", date_from=None) == {}


@pytest.mark.parametrize("count", [0, 1001, None, -3])
def test_children_out_of_range(artist, count):
    assert "children_count" in errs(artist, children_count=count)


@pytest.mark.parametrize("count", [1, 1000])
def test_children_edges_are_fine(artist, count):
    assert errs(artist, children_count=count) == {}


def test_offer_must_be_a_published_offer_of_the_artist(artist, public_offer, unpublished_offer):
    assert errs(artist, offer=public_offer.pk) == {}
    assert "offer" in errs(artist, offer=unpublished_offer.pk)
    assert "offer" in errs(artist, offer=999999)


def test_foreign_offer_is_refused(artist, public_offer):
    from apps.profiles.tests.test_publication import make_ready

    other = make_ready("drugi@example.invalid", "Drugi")
    foreign = other.offers.first()
    assert "offer" in errs(artist, offer=foreign.pk)


def test_published_offers_excludes_later_additions(artist, public_offer, unpublished_offer):
    titles = [o.pk for o in services.published_offers(artist)]
    assert public_offer.pk in titles and unpublished_offer.pk not in titles


def test_published_artist_only_for_published(artist):
    assert services.published_artist(artist.slug) == artist
    assert services.published_artist("nie-ma") is None
    artist.publication_status = "withdrawn"
    artist.save()
    assert services.published_artist(artist.slug) is None


def test_save_draft_stores_draft_and_recipient(artist, member):
    inquiry = services.save_draft(member, artist, values())
    inquiry.refresh_from_db()
    assert inquiry.status == "draft"
    assert inquiry.institution == member.institution and inquiry.author == member.user
    assert list(
        InquiryRecipient.objects.filter(inquiry=inquiry).values_list("artist", flat=True)
    ) == [artist.pk]


def test_flexible_draft_has_no_date(artist, member):
    v = values(date_kind="flexible", date_from=TODAY, date_to=TODAY)
    inquiry = services.save_draft(member, artist, v)
    assert inquiry.date_from is None and inquiry.date_to is None


def test_stash_round_trip(artist):
    session = SessionStore()
    v = values(date_kind="range", date_to=TODAY + timedelta(days=12), approx_hour=None)
    services.stash(session, artist.slug, v)
    kept = services.stashed(session, artist.slug)
    assert kept["date_from"] == v["date_from"].isoformat() and kept["approx_hour"] == ""
    assert kept["place"] == "Szkoła, Wrocław" and kept["children_count"] == 25
    assert Inquiry.objects.count() == 0
    services.drop_stash(session, artist.slug)
    assert services.stashed(session, artist.slug) is None


def test_stash_expires_after_its_lifetime(artist):
    session = SessionStore()
    services.stash(session, artist.slug, values(), now=1_000_000.0)
    ttl = services.STASH_TTL.total_seconds()
    assert services.stashed(session, artist.slug, now=1_000_000.0 + ttl) is not None
    assert services.stashed(session, artist.slug, now=1_000_000.0 + ttl + 1) is None
    assert services.STASHED_AT not in services.stashed(session, artist.slug, now=1_000_000.0)


def test_draft_for_belongs_to_the_institution_only(artist, member, other_member):
    inquiry = services.save_draft(member, artist, values())
    assert services.draft_for(member.user, inquiry.pk) == inquiry
    assert services.draft_for(other_member.user, inquiry.pk) is None
