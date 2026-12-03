"""The home page teaser (US-12.3): up to 6 publicly visible artists in the catalog's own order."""

import pytest

from apps.catalog import listing
from apps.catalog.tests.test_listing import fake_published

pytestmark = pytest.mark.django_db


def test_no_published_artists_gives_no_cards():
    assert listing.teaser_cards() == []


def test_fewer_than_six_are_all_shown():
    for number in range(3):
        fake_published(number)
    assert len(listing.teaser_cards()) == 3


def test_at_most_six_in_the_order_of_the_first_catalog_page():
    for number in range(8):
        fake_published(number)
    teaser = listing.teaser_cards()
    assert len(teaser) == listing.TEASER_SIZE == 6
    assert [c.slug for c in teaser] == [c.slug for c in listing.cards_page(None).cards][:6]


def test_limit_is_a_parameter():
    for number in range(4):
        fake_published(number)
    assert len(listing.teaser_cards(limit=2)) == 2


def test_a_deactivated_account_is_not_shown():
    gone = fake_published(1)
    fake_published(2)
    gone.user.is_active = False
    gone.user.save()
    assert [c.slug for c in listing.teaser_cards()] == ["artysta-02"]
