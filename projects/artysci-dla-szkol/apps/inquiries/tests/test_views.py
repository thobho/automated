from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts import services as accounts
from apps.accounts.tests.conftest import ROLE_EMAILS, make_artist
from apps.inquiries.models import Inquiry
from apps.trust import services as trust

from .conftest import logged_in

pytestmark = pytest.mark.django_db


def future(days=14):
    return (timezone.localdate() + timedelta(days=days)).isoformat()


def post_data(**over):
    data = {
        "date_kind": "specific",
        "date_from": future(),
        "date_to": "",
        "approx_hour": "10:30",
        "place": "Szkoła Rola, Wrocław",
        "children_count": "28",
        "age_group": "grades_0_3",
        "classes": "2a, 2b",
        "offer": "",
        "budget_pln": "900",
        "notes": "Aula na parterze, brak sceny",
    }
    return {**data, **over}


def url(artist):
    return reverse("inquiries:new", args=[artist.slug])


def test_form_prefills_place_and_lists_only_published_offers(artist, member, unpublished_offer):
    response = logged_in(member.user).get(url(artist))
    html = response.content.decode()
    assert response.status_code == 200
    assert "Szkoła Rola, Wrocław" in html
    assert "Nowa oferta bez publikacji" not in html
    assert artist.offers.exclude(pk=unpublished_offer.pk).first().title in html


def test_no_artist_contact_data_in_the_form(artist, member):
    html = logged_in(member.user).get(url(artist)).content.decode()
    assert artist.user.email not in html
    assert "tel:" not in html and "mailto:" not in html


def test_valid_post_saves_draft_and_shows_summary(artist, member):
    client = logged_in(member.user)
    response = client.post(url(artist), post_data())
    inquiry = Inquiry.objects.get()
    assert response.status_code == 302
    assert response["Location"] == reverse("inquiries:detail", args=[inquiry.pk])
    page = client.get(response["Location"])
    html = page.content.decode()
    assert page.status_code == 200 and "Wyślij" in html and "disabled" not in html
    assert artist.user.email not in html


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("date_from", (timezone.localdate() - timedelta(days=1)).isoformat()),
        ("children_count", "0"),
        ("children_count", "1001"),
    ],
)
def test_invalid_values_show_error_and_save_nothing(artist, member, field, value):
    response = logged_in(member.user).post(url(artist), post_data(**{field: value}))
    assert response.status_code == 400
    assert f'id="{field}-error"' in response.content.decode()
    assert Inquiry.objects.count() == 0


def test_range_ending_before_start_is_refused(artist, member):
    data = post_data(date_kind="range", date_from=future(10), date_to=future(5))
    response = logged_in(member.user).post(url(artist), data)
    assert response.status_code == 400 and 'id="date_to-error"' in response.content.decode()
    assert Inquiry.objects.count() == 0


def test_flexible_date_saves_without_a_date(artist, member):
    data = post_data(date_kind="flexible", date_from="", date_to="")
    response = logged_in(member.user).post(url(artist), data)
    assert response.status_code == 302
    inquiry = Inquiry.objects.get()
    assert inquiry.date_kind == "flexible" and inquiry.date_from is None


def test_foreign_offer_is_refused_in_the_form(artist, member, unpublished_offer):
    data = post_data(offer=str(unpublished_offer.pk))
    response = logged_in(member.user).post(url(artist), data)
    assert response.status_code == 400 and Inquiry.objects.count() == 0


@pytest.mark.parametrize("state", ["draft", "withdrawn"])
def test_unpublished_artist_is_404(artist, member, state):
    artist.publication_status = state
    artist.save()
    assert logged_in(member.user).get(url(artist)).status_code == 404
    assert Client().get(url(artist)).status_code == 404


def test_unknown_slug_is_404(member):
    assert logged_in(member.user).get("/zapytania/nowe/nie-ma-takiej/").status_code == 404


def test_artist_and_staff_are_refused(artist, member, legal_documents):
    other_artist = make_artist("inny.artysta@example.invalid")
    admin = accounts.create_admin(ROLE_EMAILS["admin"])[0]
    for user in (other_artist, admin):
        trust.record_acceptance(user, ["terms", "privacy"])
    assert logged_in(other_artist).get(url(artist)).status_code == 403
    assert logged_in(admin).get(url(artist)).status_code == 403


def test_foreign_draft_is_404_for_another_institution(artist, member, other_member):
    inquiry_url = logged_in(member.user).post(url(artist), post_data())["Location"]
    assert logged_in(member.user).get(inquiry_url).status_code == 200
    assert logged_in(other_member.user).get(inquiry_url).status_code == 404
    assert Client().get(inquiry_url).status_code == 302  # anonymous: to the login page


# --- the draft survives login (no database row before it) ----------------------------------------


def test_anonymous_values_survive_the_login_link(artist, member):
    client = Client()
    response = client.post(url(artist), post_data())
    assert response.status_code == 302
    assert response["Location"] == f"/logowanie/?next={url(artist)}"
    assert Inquiry.objects.count() == 0  # nothing stored before the login

    _, token, _ = accounts.create_challenge(member.user)
    login = client.post(reverse("accounts:login_link"), {"t": token, "next": url(artist)})
    assert login.status_code == 302 and login["Location"] == url(artist)
    assert Inquiry.objects.count() == 0

    html = client.get(url(artist)).content.decode()
    for typed in ("Szkoła Rola, Wrocław", "28", "2a, 2b", "Aula na parterze, brak sceny", "900"):
        assert typed in html
    assert f'value="{future()}"' in html
    assert 'value="10:30' in html
    assert "selected" in html

    saved = client.post(url(artist), post_data())  # submit again as the logged-in member
    assert saved.status_code == 302 and Inquiry.objects.count() == 1
    # the stash is gone; the next open shows the defaults again
    assert "Aula na parterze" not in client.get(url(artist)).content.decode()


def test_unconfirmed_member_gets_a_database_draft_that_opens_after_confirmation(artist, member):
    member.user.email_confirmed_at = None
    member.user.save()
    client = logged_in(member.user)
    response = client.post(url(artist), post_data())
    inquiry = Inquiry.objects.get()  # the draft row exists before the confirmation
    assert inquiry.institution == member.institution and inquiry.status == "draft"
    detail = reverse("inquiries:detail", args=[inquiry.pk])
    assert response.status_code == 302 and response["Location"] == f"/logowanie/?next={detail}"
    assert "inquiry_drafts" not in client.session  # nothing kept only in this browser
    # before confirming, the draft page sends them to log in (which confirms the e-mail)
    assert client.get(detail)["Location"] == f"/logowanie/?next={detail}"

    # the e-mailed link opened in another browser (e.g. the mail app on a phone)
    phone = Client()
    _, token, _ = accounts.create_challenge(member.user)
    login = phone.post(reverse("accounts:login_link"), {"t": token, "next": detail})
    assert login.status_code == 302 and login["Location"] == detail
    member.user.refresh_from_db()
    assert member.user.is_confirmed
    page = phone.get(detail)
    html = page.content.decode()
    assert page.status_code == 200
    for typed in ("Szkoła Rola, Wrocław", "28", "2a, 2b", "Aula na parterze, brak sceny", "900"):
        assert typed in html
    assert "10:30" in html and inquiry.get_age_group_display() in html
    assert Inquiry.objects.count() == 1


def test_unconfirmed_member_form_says_the_draft_is_kept_on_the_account(artist, member):
    member.user.email_confirmed_at = None
    member.user.save()
    html = logged_in(member.user).get(url(artist)).content.decode()
    assert "Szkic zapiszemy na koncie placówki" in html


def test_field_with_an_error_points_at_its_message(artist, member):
    response = logged_in(member.user).post(url(artist), post_data(children_count="0"))
    html = response.content.decode()
    assert 'aria-describedby="children_count-error"' in html and 'aria-invalid="true"' in html
    assert 'aria-describedby="date-hint"' in html  # the hint stays linked without an error
    late = logged_in(member.user).post(url(artist), post_data(date_from="2000-01-01"))
    assert 'aria-describedby="date-hint date_from-error"' in late.content.decode()


def test_stash_is_per_artist_and_per_browser(artist, member):
    client = Client()
    client.post(url(artist), post_data())
    assert "Aula na parterze" in client.get(url(artist)).content.decode()
    assert "Aula na parterze" not in Client().get(url(artist)).content.decode()


def test_invalid_anonymous_form_is_not_stashed(artist):
    client = Client()
    client.post(url(artist), post_data(children_count="0"))
    assert "Aula na parterze" not in client.get(url(artist)).content.decode()


def test_login_page_keeps_next_in_the_emailed_link(artist, member, queue):
    client = Client()
    client.post(
        reverse("accounts:login"),
        {"email": member.user.email, "next": url(artist)},
    )
    jobs = [j for j in queue.jobs.values() if j["task_name"] == "accounts.send_login_email"]
    assert jobs and jobs[0]["args"]["next_path"] == url(artist)


def test_registration_keeps_next(artist, queue):
    page = Client().get(reverse("institutions:register") + f"?next={url(artist)}")
    assert f'name="next" value="{url(artist)}"' in page.content.decode()
    evil = Client().get(reverse("institutions:register") + "?next=https://evil.example/")
    assert "evil.example" not in evil.content.decode()
