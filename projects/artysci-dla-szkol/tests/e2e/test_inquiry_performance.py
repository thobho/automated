"""The artist and the institution answer "Czy występ się odbył?" (US-5.7, D22): the artist's answer
is shown but does not decide; the institution's "Tak" makes it `zrealizowane`. Synthetic data."""

import uuid
from datetime import timedelta

import pytest
from axe_playwright_python.sync_playwright import Axe


def _seed():
    from decimal import Decimal

    from django.utils import timezone

    from apps.accounts import services as accounts
    from apps.accounts.tests.conftest import make_institution_member
    from apps.inquiries.models import (
        BillingForm,
        Inquiry,
        InquiryRecipient,
        InquiryStatus,
        RecipientOffer,
        RecipientStatus,
    )
    from apps.institutions.models import InstitutionMember
    from apps.profiles import publication
    from apps.profiles.tests.test_publication import make_ready
    from apps.trust import services as trust

    # Letters only: random digits in the name can read as a phone number and block publishing (D9).
    tag = "".join(chr(97 + int(c, 16)) for c in uuid.uuid4().hex[:8])
    artist = publication.publish(make_ready(f"e2e-perf-{tag}@example.invalid", f"Zespol{tag}"))
    school = make_institution_member(f"e2e-perf-szkola-{tag}@example.invalid")
    school.email_confirmed_at = timezone.now()
    school.save()
    member = InstitutionMember.objects.get(user=school)
    required = [kind for kind in ("terms", "privacy") if trust.current(kind) is not None]
    if required:
        for user in (artist.user, school):
            trust.record_acceptance(user, required)
    inquiry = Inquiry.objects.create(
        institution=member.institution,
        author=school,
        status=InquiryStatus.ACCEPTED,
        date_kind="flexible",
        place="Aula Występu",
        children_count=30,
        sent_at=timezone.now() - timedelta(days=5),
    )
    row = InquiryRecipient.objects.create(
        inquiry=inquiry, artist=artist, status=RecipientStatus.ACCEPTED
    )
    RecipientOffer.objects.create(
        recipient=row,
        price_pln=Decimal("900.00"),
        billing_form=BillingForm.VAT_INVOICE,
        includes="Występ",
        proposed_date=timezone.localdate() - timedelta(days=1),
        valid_until=timezone.localdate() + timedelta(days=10),
    )
    return {
        "inquiry": inquiry.pk,
        "school": accounts.create_challenge(school)[1],
        "artist": accounts.create_challenge(artist.user)[1],
    }


@pytest.fixture
def data(django_db_blocker):
    with django_db_blocker.unblock():
        yield _seed()


def _login(browser, base_url, token, next_path, width=800):
    page = browser.new_context(viewport={"width": width, "height": 800}).new_page()
    page.goto(f"{base_url}/logowanie/link/?t={token}&next={next_path}")
    page.locator("main").get_by_role("button").first.click()
    page.wait_for_load_state()
    return page


def test_artist_then_institution_answer(browser, base_url, data, shot_dir):
    path = f"/zapytania/{data['inquiry']}/wystep/"
    artist = _login(browser, base_url, data["artist"], path, width=360)
    assert artist.get_by_role("heading", name="Czy występ się odbył?").is_visible()
    artist.get_by_role("button", name="Tak, odbył się").click()
    artist.wait_for_load_state()
    assert "występ się odbył" in artist.locator("#answer-artist").inner_text()
    assert artist.get_by_role("button", name="Tak, odbył się").count() == 0
    artist.screenshot(path=str(shot_dir / "performance-artist.png"), full_page=True)

    school = _login(browser, base_url, data["school"], path)
    assert "występ się odbył" in school.locator("#answer-artist").inner_text()
    assert "zaakceptowane" in school.locator("#recipient-status").inner_text()
    violations = Axe().run(school).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]
    school.screenshot(path=str(shot_dir / "performance-institution.png"), full_page=True)
    school.get_by_role("button", name="Tak, odbył się").click()
    school.wait_for_load_state()
    assert "zrealizowane" in school.locator("#recipient-status").inner_text()
    assert school.get_by_role("button", name="Nie odbył się").count() == 0
    school.goto(f"{base_url}/zapytania/{data['inquiry']}/wyslane/")
    assert "zrealizowane" in school.locator("#chosen-status").inner_text()
