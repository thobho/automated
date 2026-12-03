"""The institution compares two offers, accepts one and sees the contact (US-5.5); the rejected
artist does not. Synthetic data (`example.invalid`)."""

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

    # Letters only: "Zespol1" + 8 random digits reads as a phone number and blocks publishing (D9).
    tag = "".join(chr(97 + int(c, 16)) for c in uuid.uuid4().hex[:8])
    artists = [
        publication.publish(make_ready(f"e2e-dec-{i}-{tag}@example.invalid", f"Zespol{i}{tag}"))
        for i in (1, 2)
    ]
    school = make_institution_member(f"e2e-dec-szkola-{tag}@example.invalid")
    school.email_confirmed_at = timezone.now()
    school.save()
    member = InstitutionMember.objects.get(user=school)
    required = [kind for kind in ("terms", "privacy") if trust.current(kind) is not None]
    if required:
        for user in (artists[0].user, artists[1].user, school):
            trust.record_acceptance(user, required)
    inquiry = Inquiry.objects.create(
        institution=member.institution,
        author=school,
        status=InquiryStatus.NEW,
        date_kind="flexible",
        place="Aula Decyzji",
        children_count=30,
        sent_at=timezone.now(),
    )
    for artist, price in zip(artists, ("1300.00", "950.00"), strict=True):
        row = InquiryRecipient.objects.create(
            inquiry=inquiry, artist=artist, status=RecipientStatus.OFFER_SENT
        )
        RecipientOffer.objects.create(
            recipient=row,
            price_pln=Decimal(price),
            billing_form=BillingForm.VAT_INVOICE,
            includes="Występ i warsztat",
            valid_until=timezone.localdate() + timedelta(days=10),
        )
    tokens = {
        key: accounts.create_challenge(user)[1]
        for key, user in (("school", school), ("a", artists[0].user), ("b", artists[1].user))
    }
    return {
        "inquiry": inquiry.pk,
        "tokens": tokens,
        "names": [a.name for a in artists],
        "school_email": school.email,
    }


@pytest.fixture
def data(django_db_blocker):
    with django_db_blocker.unblock():
        yield _seed()


def _login(browser, base_url, token, next_path, width=1100):
    page = browser.new_context(viewport={"width": width, "height": 800}).new_page()
    page.goto(f"{base_url}/logowanie/link/?t={token}&next={next_path}")
    page.locator("main").get_by_role("button").first.click()
    page.wait_for_load_state()
    return page


def test_compare_accept_and_contact(browser, base_url, data, shot_dir):
    sent = f"/zapytania/{data['inquiry']}/wyslane/"
    page = _login(browser, base_url, data["tokens"]["school"], sent)
    table = page.locator("#compare")
    assert table.is_visible()
    text = table.inner_text()
    assert "1300,00" in text and "950,00" in text and "Występ i warsztat" in text
    assert page.locator("[style]").count() == 0
    page.screenshot(path=str(shot_dir / "decision-compare.png"), full_page=True)
    violations = Axe().run(page).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]

    page.get_by_role("link", name=f"Akceptuj ofertę: {data['names'][0]}").click()
    page.wait_for_load_state()
    assert "wstępna rezerwacja" in page.locator("#reservation-note").inner_text().lower()
    page.screenshot(path=str(shot_dir / "decision-confirm.png"), full_page=True)
    violations = Axe().run(page).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]
    page.get_by_role("button", name="Potwierdzam akceptację").click()
    page.wait_for_load_state()
    assert page.locator("#accepted").is_visible()
    assert data["names"][0] in page.locator("#accepted").inner_text()
    assert page.get_by_role("link", name="Akceptuj ofertę", exact=False).count() == 0
    page.screenshot(path=str(shot_dir / "decision-accepted.png"), full_page=True)

    received = f"/zapytania/{data['inquiry']}/otrzymane/"
    winner = _login(browser, base_url, data["tokens"]["a"], received, width=360)
    assert data["school_email"] in winner.locator("#institution-contact").inner_text()
    loser = _login(browser, base_url, data["tokens"]["b"], received, width=360)
    assert loser.locator("#institution-contact").count() == 0
    assert data["school_email"] not in loser.content()
    assert "odrzucone przez placówkę" in loser.locator("#recipient-status").inner_text()
    winner.screenshot(path=str(shot_dir / "decision-artist-contact.png"), full_page=True)


def test_reject_one_offer_on_a_phone(browser, base_url, data, shot_dir):
    page = _login(
        browser, base_url, data["tokens"]["school"], f"/zapytania/{data['inquiry']}/wyslane/", 360
    )
    page.screenshot(path=str(shot_dir / "decision-compare-phone.png"), full_page=True)
    page.get_by_role("button", name=f"Odrzuć ofertę: {data['names'][1]}").click()
    page.wait_for_load_state()
    assert "odrzucona" in page.locator("#compare").inner_text().lower()
    assert page.get_by_role("link", name=f"Akceptuj ofertę: {data['names'][0]}").is_visible()
