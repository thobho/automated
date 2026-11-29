"""Fixtures: a published artist with offers, institution members, a logged-in client."""

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from apps.accounts.tests.conftest import (  # noqa: F401  (fixtures)
    clock,
    legal_documents,
    make_institution_member,
    queue,
)
from apps.artists.models import Offer
from apps.institutions.models import Institution, InstitutionMember
from apps.profiles import publication
from apps.profiles.tests.test_publication import make_ready
from apps.trust import services as trust


@pytest.fixture(autouse=True)
def _jobs_in_memory(queue):  # noqa: F811
    return queue


@pytest.fixture
def artist(legal_documents):  # noqa: F811
    """A published artist: the offers present at publication are the public ones."""
    published = publication.publish(make_ready("wystawiony@example.invalid", "Teatr Wystawiony"))
    return published


@pytest.fixture
def public_offer(artist):
    return Offer.objects.filter(artist=artist).order_by("position", "pk").first()


@pytest.fixture
def unpublished_offer(artist):
    """Added after the last publication: not on the public page."""
    return Offer.objects.create(
        artist=artist, title="Nowa oferta bez publikacji", description="Opis", price_on_request=True
    )


@pytest.fixture
def member(legal_documents):  # noqa: F811
    user = make_institution_member()
    from django.utils import timezone

    user.email_confirmed_at = timezone.now()
    user.save()
    trust.record_acceptance(user, ["terms", "privacy"])
    return InstitutionMember.objects.get(user=user)


@pytest.fixture
def other_member(legal_documents):  # noqa: F811
    user = get_user_model().objects.create_user(email="inna.placowka@example.invalid")
    from django.utils import timezone

    user.email_confirmed_at = timezone.now()
    user.save()
    institution = Institution.objects.create(
        institution_type="kindergarten",
        name="Przedszkole Inne",
        locality="Opole",
        voivodeship="opolskie",
    )
    trust.record_acceptance(user, ["terms", "privacy"])
    return InstitutionMember.objects.create(user=user, institution=institution, function="teacher")


def logged_in(user) -> Client:
    client = Client()
    client.force_login(user)
    return client
