"""The synthetic demo artists of `manage.py seed` (E12/US-12.7, D57)."""

import re

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse

from apps.artists import demo, services
from apps.artists.models import (
    Artist,
    ArtistAudience,
    ArtistType,
    ArtistVoivodeship,
    Material,
    MaterialKind,
    Offer,
    PublicationStatus,
    ScanStatus,
)
from apps.catalog.models import ArtistEntry, CatalogEntry
from apps.core import media
from apps.notifications.models import OutboxEmail
from apps.profiles.models import PageVersion, PublishedPage
from apps.trust.models import ArtistStatement

pytestmark = pytest.mark.django_db


def demo_artists():
    return list(
        Artist.objects.filter(user__email__in=[spec.email for spec in demo.DEMO_ARTISTS])
        .select_related("user", "published_page")
        .order_by("user__email")
    )


def test_seed_publishes_sixteen_demo_artists_with_pages_offers_and_images(client):
    call_command("seed")
    users = get_user_model().objects.filter(email__in=[s.email for s in demo.DEMO_ARTISTS])
    assert users.count() == demo.DEMO_COUNT
    assert all(user.email.endswith("@example.invalid") for user in users)
    assert not any(user.has_usable_password() for user in users)

    artists = demo_artists()
    assert len(artists) == demo.DEMO_COUNT
    assert {artist.user.email for artist in artists} == {s.email for s in demo.DEMO_ARTISTS}
    for artist in artists:
        assert services.basics_complete(artist)
        assert artist.publication_status == PublicationStatus.PUBLISHED
        assert artist.slug
        snapshot = getattr(artist, "published_page", None)
        assert snapshot is not None
        assert snapshot.version_number == 1
        assert snapshot.content["about"].strip()
        assert snapshot.data["materials"]
        assert 1 <= services.offers_for(artist).count() <= 3
        assert ArtistEntry.objects.filter(artist=artist, entry__kind="topic").exists()
        assert ArtistEntry.objects.filter(artist=artist, entry__kind="form").exists()

        offers = services.offers_for(artist)
        assert all(offer.price_pln and offer.duration_minutes for offer in offers)

        photo = Material.objects.get(
            artist=artist, kind=MaterialKind.PHOTO, status=ScanStatus.READY
        )
        assert photo.alt_text.strip()
        assert (photo.width, photo.height) == (demo.POSTER_WIDTH, demo.POSTER_HEIGHT)
        assert media.private_storage().exists(photo.storage_key)

    assert CatalogEntry.objects.filter(artist__in=artists).count() == demo.DEMO_COUNT
    response = client.get(reverse("catalog:list"))
    assert response.status_code == 200
    html = response.content.decode()
    assert html.count('class="catalog-card__photo"') == demo.DEMO_COUNT
    alts = re.findall(r'class="catalog-card__photo"[^>]*alt="([^"]*)"', html)
    assert len(alts) == demo.DEMO_COUNT
    assert all(alt.strip() for alt in alts)
    assert all(spec.name in html for spec in demo.DEMO_ARTISTS)


def test_demo_artists_are_varied():
    call_command("seed")
    artists = demo_artists()
    types = {artist.artist_type for artist in artists}
    assert {ArtistType.THEATRE, ArtistType.MUSIC, ArtistType.WORKSHOPS} <= types
    assert len(types) >= 5
    assert (
        len(
            set(
                ArtistVoivodeship.objects.filter(artist__in=artists).values_list(
                    "voivodeship", flat=True
                )
            )
        )
        >= 10
    )
    assert (
        len(
            set(
                ArtistAudience.objects.filter(artist__in=artists).values_list("audience", flat=True)
            )
        )
        >= 5
    )
    for artist in artists:
        assert artist.audiences.exists()
        assert artist.voivodeships.exists()


def _snapshot():
    artists = Artist.objects.filter(user__email__startswith="demo")
    return {
        "users": get_user_model().objects.filter(email__startswith="demo").count(),
        "artists": artists.count(),
        "offers": Offer.objects.filter(artist__in=artists).count(),
        "materials": Material.objects.filter(artist__in=artists).count(),
        "keys": sorted(
            Material.objects.filter(artist__in=artists).values_list("storage_key", flat=True)
        ),
        "versions": PageVersion.objects.filter(artist__in=artists).count(),
        "pages": PublishedPage.objects.filter(artist__in=artists).count(),
        "statements": ArtistStatement.objects.filter(artist__in=artists).count(),
        "entries": ArtistEntry.objects.filter(artist__in=artists).count(),
        "catalog": CatalogEntry.objects.filter(artist__in=artists).count(),
    }


def test_seed_is_idempotent_for_demo_artists(capsys):
    call_command("seed")
    first = _snapshot()
    capsys.readouterr()
    call_command("seed")
    assert _snapshot() == first
    assert "0 demo artist profiles" in capsys.readouterr().out


def test_seed_refuses_when_demo_data_is_off_like_production(settings):
    settings.DEMO_DATA_ENABLED = False
    with pytest.raises(CommandError, match="DEMO_DATA_ENABLED"):
        call_command("seed")
    assert get_user_model().objects.count() == 0
    assert Artist.objects.count() == 0
    assert Material.objects.count() == 0
    assert Offer.objects.count() == 0


def test_seed_publishes_without_queueing_an_e_mail():
    call_command("seed")
    assert not OutboxEmail.objects.filter(kind="profile_published").exists()


def test_seed_does_not_republish_a_withdrawn_demo_artist():
    from apps.profiles import publication

    call_command("seed")
    artist = demo_artists()[0]
    publication.withdraw(artist)
    first = _snapshot()
    call_command("seed")
    artist.refresh_from_db()
    assert artist.publication_status == PublicationStatus.WITHDRAWN
    assert not CatalogEntry.objects.filter(artist=artist).exists()
    assert _snapshot() == first


def test_demo_artists_alone_leave_terms_and_privacy_and_other_users_alone():
    """`seed_demo_artists()` (what the browser test seeds into the shared database) publishes no
    terms or privacy version, so a user who accepted them is not sent to re-acceptance."""
    from apps.trust import services as trust
    from apps.trust.models import LegalDocument

    for kind in (LegalDocument.Kind.TERMS, LegalDocument.Kind.PRIVACY):
        trust.publish(kind, "Treść testowa", material=True)
    for kind in (LegalDocument.Kind.CHILD_PROTECTION, LegalDocument.Kind.MATERIAL_RIGHTS):
        trust.publish(kind, "Treść testowa", material=False)
    user = get_user_model().objects.create_user(email="inny@example.invalid")
    trust.record_acceptance(user, [LegalDocument.Kind.TERMS, LegalDocument.Kind.PRIVACY])
    documents = LegalDocument.objects.count()

    assert demo.seed_demo_artists() == demo.DEMO_COUNT
    assert LegalDocument.objects.count() == documents
    assert trust.pending_acceptances(user) == []
    assert len(demo.demo_artists()) == demo.DEMO_COUNT
    assert all(a.publication_status == PublicationStatus.PUBLISHED for a in demo.demo_artists())


def test_each_demo_artist_has_a_person_free_poster():
    call_command("seed")
    for artist in demo_artists():
        photo = Material.objects.get(
            artist=artist, kind=MaterialKind.PHOTO, status=ScanStatus.READY
        )
        with media.private_storage().open(photo.storage_key, "rb") as handle:
            head = handle.read(8)
        assert head == b"\x89PNG\r\n\x1a\n"
