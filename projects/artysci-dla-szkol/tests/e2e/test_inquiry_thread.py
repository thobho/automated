"""The message thread of an inquiry (US-5.6) in a real browser on a phone: the institution writes,
the artist sees it and replies, a bad text shows a Polish error, `<script>` stays text, and a
second artist of the same inquiry gets 404. Synthetic data (`example.invalid`)."""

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
    artist = publication.publish(make_ready(f"e2e-thr-{tag}@example.invalid", f"Zespol{tag}"))
    other = publication.publish(make_ready(f"e2e-thr2-{tag}@example.invalid", f"Inny{tag}"))
    school = make_institution_member(f"e2e-thr-szkola-{tag}@example.invalid")
    school.email_confirmed_at = timezone.now()
    school.save()
    member = InstitutionMember.objects.get(user=school)
    required = [kind for kind in ("terms", "privacy") if trust.current(kind) is not None]
    if required:
        for user in (artist.user, other.user, school):
            trust.record_acceptance(user, required)
    inquiry = Inquiry.objects.create(
        institution=member.institution,
        author=school,
        status=InquiryStatus.NEW,
        date_kind="flexible",
        place="Aula Rozmowy",
        children_count=22,
        sent_at=timezone.now(),
    )
    rows = [InquiryRecipient.objects.create(inquiry=inquiry, artist=a) for a in (artist, other)]
    return {
        "inquiry": inquiry.pk,
        "row": rows[0].pk,
        "other_row": rows[1].pk,
        "artist_token": accounts.create_challenge(artist.user)[1],
        "school_token": accounts.create_challenge(school)[1],
        "other_token": accounts.create_challenge(other.user)[1],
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


def _no_serious_axe(page):
    violations = Axe().run(page).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]


def test_institution_and_artist_exchange_messages(browser, base_url, data, shot_dir):
    thread = f"/zapytania/{data['inquiry']}/adresaci/{data['row']}/watek/"
    school = _login(
        browser, base_url, data["school_token"], f"/zapytania/{data['inquiry']}/wyslane/"
    )
    school.locator("#threads").get_by_role("link", name=f"Rozmowa z: {data['name']}").click()
    school.wait_for_load_state()
    assert school.url.endswith(thread)
    assert school.locator("[style]").count() == 0

    # an empty text: the same page with a Polish error, nothing stored
    school.get_by_role("button", name="Wyślij wiadomość").click()
    school.wait_for_load_state()
    assert "Napisz wiadomość." in school.locator("#message-body-error, .field__error").inner_text()
    assert school.locator("#messages").count() == 0
    _no_serious_axe(school)

    school.get_by_label("Twoja wiadomość").fill(
        "Czy sala 10 × 8 m wystarczy? <script>alert(1)</script>"
    )
    school.get_by_role("button", name="Wyślij wiadomość").click()
    school.wait_for_load_state()
    text = school.locator("#messages").inner_text()
    assert "<script>alert(1)</script>" in text and "Placówka" in text
    school.screenshot(path=str(shot_dir / "thread-institution.png"), full_page=True)
    _no_serious_axe(school)

    artist = _login(
        browser, base_url, data["artist_token"], f"/zapytania/{data['inquiry']}/otrzymane/"
    )
    artist.locator("#thread-link").click()
    artist.wait_for_load_state()
    assert "Czy sala 10 × 8 m wystarczy?" in artist.locator("#messages").inner_text()
    artist.get_by_label("Twoja wiadomość").fill("Tak, wystarczy.")
    artist.get_by_role("button", name="Wyślij wiadomość").click()
    artist.wait_for_load_state()
    assert "Tak, wystarczy." in artist.locator("#messages").inner_text()
    artist.screenshot(path=str(shot_dir / "thread-artist.png"), full_page=True)
    _no_serious_axe(artist)

    school.goto(f"{base_url}{thread}")
    assert "Tak, wystarczy." in school.locator("#messages").inner_text()


def test_another_artist_of_the_inquiry_gets_404(browser, base_url, data):
    other = _login(
        browser, base_url, data["other_token"], f"/zapytania/{data['inquiry']}/otrzymane/"
    )
    response = other.goto(f"{base_url}/zapytania/{data['inquiry']}/adresaci/{data['row']}/watek/")
    assert response.status == 404
