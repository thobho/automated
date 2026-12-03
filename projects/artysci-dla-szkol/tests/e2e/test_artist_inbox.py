"""The artist inbox (US-5.3) in a real browser: an artist sees an unread and a read inquiry,
opens the unread one and its mark and the navigation count disappear. Synthetic data
(`example.invalid`)."""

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
    artist = publication.publish(make_ready(f"e2e-inbox-{tag}@example.invalid", f"Zespol{tag}"))
    school = make_institution_member(f"e2e-inbox-szkola-{tag}@example.invalid")
    member = InstitutionMember.objects.get(user=school)
    member.institution.name = f"Szkola Inbox {tag}"
    member.institution.save()
    required = [kind for kind in ("terms", "privacy") if trust.current(kind) is not None]
    if required:
        trust.record_acceptance(artist.user, required)
    now = timezone.now()
    for place, read in (("Aula Nieprzeczytana", None), ("Aula Przeczytana", now)):
        inquiry = Inquiry.objects.create(
            institution=member.institution,
            author=school,
            status=InquiryStatus.NEW,
            date_kind="flexible",
            place=place,
            children_count=22,
            sent_at=now,
        )
        InquiryRecipient.objects.create(inquiry=inquiry, artist=artist, read_at=read)
    _, token, _ = accounts.create_challenge(artist.user)
    return {"tag": tag, "token": token}


@pytest.fixture
def data(django_db_blocker):
    with django_db_blocker.unblock():
        yield _seed()


def test_unread_mark_disappears_after_opening(browser, base_url, data, shot_dir):
    page = browser.new_context(viewport={"width": 360, "height": 740}).new_page()
    page.goto(f"{base_url}/logowanie/link/?t={data['token']}&next=/panel/zapytania/")
    page.locator("main").get_by_role("button").first.click()
    page.wait_for_load_state()

    assert page.url.endswith("/panel/zapytania/")
    assert page.locator(".inquiry-row").count() == 2
    assert page.locator(".unread-mark").count() == 1
    assert "1 nowe" in page.locator("#inbox-unread").inner_text()
    assert page.locator("[style]").count() == 0
    violations = Axe().run(page).response["violations"]
    assert not [v for v in violations if v["impact"] in ("critical", "serious")]
    page.screenshot(path=str(shot_dir / "artist-inbox.png"), full_page=True)

    page.locator(".inquiry-row.unread a").click()
    page.wait_for_load_state()
    assert "Aula Nieprzeczytana" in page.content()
    assert "Status: nowe" in page.locator("#recipient-status").inner_text()

    page.goto(f"{base_url}/panel/zapytania/")
    assert page.locator(".unread-mark").count() == 0
    assert page.locator("#inbox-unread").count() == 0

    page.goto(f"{base_url}/panel/zapytania/?status=declined")
    assert page.locator("#inbox-empty").is_visible()
