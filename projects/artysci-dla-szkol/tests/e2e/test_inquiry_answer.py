"""The artist answers an inquiry (US-5.4) in a real browser on a phone: opens it from the inbox,
sends an offer, and the institution's page shows it. Synthetic data (`example.invalid`)."""

import uuid

import pytest
from axe_playwright_python.sync_playwright import Axe


def _seed():
    from django.utils import timezone

    from apps.accounts import services as accounts
    from apps.accounts.tests.conftest import make_institution_member
    from apps.inquiries.models import Inquiry, InquiryRecipient, InquiryStatus
    from apps.institutions.models import InstitutionMember
    from apps.profiles import publication
    from apps.profiles.tests.test_publication import make_ready
    from apps.trust import services as trust

    # Letters only: random digits in the name can read as a phone number and block publishing (D9).
    tag = "".join(chr(97 + int(c, 16)) for c in uuid.uuid4().hex[:8])
    artist = publication.publish(make_ready(f"e2e-ans-{tag}@example.invalid", f"Zespol{tag}"))
    school = make_institution_member(f"e2e-ans-szkola-{tag}@example.invalid")
    school.email_confirmed_at = timezone.now()
    school.save()
    member = InstitutionMember.objects.get(user=school)
    required = [kind for kind in ("terms", "privacy") if trust.current(kind) is not None]
    if required:
        trust.record_acceptance(artist.user, required)
        trust.record_acceptance(school, required)
    now = timezone.now()
    inquiry = Inquiry.objects.create(
        institution=member.institution,
        author=school,
        status=InquiryStatus.NEW,
        date_kind="flexible",
        place="Aula Odpowiedzi",
        children_count=22,
        sent_at=now,
    )
    InquiryRecipient.objects.create(inquiry=inquiry, artist=artist)
    _, artist_token, _ = accounts.create_challenge(artist.user)
    _, school_token, _ = accounts.create_challenge(school)
    return {
        "tag": tag,
        "inquiry": inquiry.pk,
        "artist_token": artist_token,
        "school_token": school_token,
        "name": artist.name,
    }


@pytest.fixture
def data(django_db_blocker):
    with django_db_blocker.unblock():
        yield _seed()


def _login(browser, base_url, token, next_path):
    page = browser.new_context(viewport={"width": 360, "height": 740}).new_page()
    page.goto(f"{base_url}/logowanie/link/?t={token}&next={next_path}")
    page.locator("main").get_by_role("button").first.click()
    page.wait_for_load_state()
    return page


def test_artist_sends_an_offer_and_the_institution_sees_it(browser, base_url, data, shot_dir):
    page = _login(
        browser, base_url, data["artist_token"], f"/zapytania/{data['inquiry']}/otrzymane/"
    )
    assert page.locator("#offer-form").is_visible() and page.locator("#decline-form").is_visible()
    assert page.locator("[style]").count() == 0
    page.screenshot(path=str(shot_dir / "artist-answer-forms.png"), full_page=True)

    # an invalid offer: the same page with a Polish error at the field, nothing sent
    page.get_by_label("Cena brutto (zł)").fill("0")
    page.get_by_label("Co obejmuje cena").fill("Występ 45 minut")
    page.get_by_label("faktura VAT", exact=True).check()
    page.get_by_role("button", name="Wyślij ofertę").last.click()
    page.wait_for_load_state()
    assert (
        "Cena brutto musi być większa od zera."
        in page.locator("#offer-price_pln-error").inner_text()
    )
    violations = Axe().run(page).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]

    page.get_by_label("Cena brutto (zł)").fill("1200,00")
    page.get_by_role("button", name="Wyślij ofertę").last.click()
    page.wait_for_load_state()
    assert "oferta wysłana" in page.locator("#recipient-status").inner_text()
    answer = page.locator("#my-answer").inner_text()
    assert "1200,00 zł" in answer and "faktura VAT" in answer and "Występ 45 minut" in answer
    assert page.locator("#offer-form").count() == 0
    page.screenshot(path=str(shot_dir / "artist-answer-sent.png"), full_page=True)

    school = _login(
        browser, base_url, data["school_token"], f"/zapytania/{data['inquiry']}/wyslane/"
    )
    text = school.locator("#compare").inner_text()
    assert data["name"] in text and "1200,00 zł" in text and "faktura VAT" in text
    violations = Axe().run(school).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]
    school.screenshot(path=str(shot_dir / "institution-sees-offer.png"), full_page=True)
