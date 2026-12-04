"""The page quality standard in the pipeline (T48, US-3.8): thresholds, generation status, section
runs, publication blocker, gallery rule, admin override and what the artist sees."""

import json

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from apps.analytics.models import Event
from apps.artists.models import MaterialKind
from apps.profiles import generation, pages, publication, sections
from apps.profiles.content import MIN_GALLERY_PHOTOS, page_content_for
from apps.profiles.models import AICall, PageVersion
from apps.quality import services as quality
from apps.quality import standard
from apps.quality.models import Generation, GenerationReview

from . import test_publication
from .factories import FakeWithReview, add_material, make_seed_artist, valid_profile, valid_review

pytestmark = pytest.mark.django_db

HELD = "Profil czeka na przegląd"


@pytest.fixture
def fake(monkeypatch):
    from apps.profiles import ai

    client = FakeWithReview(reply=json.dumps(valid_profile()), cost_usd="0.001")
    monkeypatch.setattr(ai, "get_client", lambda: client)
    return client


@pytest.fixture
def artist(fake):
    return make_seed_artist()


def run(artist):
    return generation.run_generation(generation.request_generation(artist, "manual").pk)


def codes(done):
    return [f["code"] for f in done.report["standard"]["failed"]]


# --- the thresholds ---------------------------------------------------------------------------


def test_all_scores_at_least_four_is_ready_with_a_version(artist, fake):
    fake.review = valid_review(wiernosc=4, ton=4)
    done = run(artist)
    assert done.status == Generation.Status.READY
    assert done.report["standard"]["passed"] is True
    assert done.report["standard"]["scores"]["wiernosc"] == 4
    assert PageVersion.objects.filter(generation=done).count() == 1
    assert pages.standard_passed(artist, pages.current_version(artist))


def test_one_score_of_three_holds_the_generation_with_its_quotes(artist, fake):
    quote = "Opis testowy."
    fake.review = {
        "scores": valid_review(jezyk=3)["scores"],
        "problems": [{"dimension": "jezyk", "quote": quote, "explanation": "Sztywny język."}],
    }
    done = run(artist)
    assert done.status == Generation.Status.REVIEW
    assert not PageVersion.objects.exists()
    assert codes(done) == ["score_jezyk"]
    failed = done.report["standard"]["failed"][0]
    assert failed["details"]["score"] == 3 and "język" in failed["reason"]
    assert failed["details"]["problems"][0]["quote"] == quote
    assert done.report["standard"]["problems"][0]["unverified"] is False


def test_the_artist_only_sees_the_neutral_held_state(artist, fake):
    fake.review = {
        "scores": valid_review(ton=2)["scores"],
        "problems": [{"dimension": "ton", "quote": "Opis testowy.", "explanation": "TAJNA-UWAGA"}],
    }
    run(artist)
    web = Client()
    web.force_login(artist.user)
    body = web.get("/artysta/profil/generowanie/status/").content.decode()
    page = web.get("/artysta/profil/generowanie/").content.decode()
    assert HELD in body + page
    for text in (body, page):
        assert "TAJNA-UWAGA" not in text and "score_ton" not in text


def test_an_invalid_review_reply_never_passes(artist, fake):
    fake.review = {"unexpected": "bez ocen"}  # not the review schema
    done = run(artist)
    assert done.status == Generation.Status.REVIEW
    assert codes(done) == ["review_missing"]
    assert done.report["standard"]["failed"][0]["details"]["reason"]
    assert done.report["standard"]["scores"] == {}


@pytest.mark.parametrize(
    "error",
    [
        lambda ai: ai.AIProviderError("boom", code="provider_error"),
        lambda ai: ai.AICapExceeded("cap"),
        lambda ai: ai.AIDisabled("off"),
    ],
    ids=["provider-error", "cost-cap", "kill-switch"],
)
def test_an_ai_failure_on_the_review_never_passes(artist, fake, monkeypatch, error):
    from apps.profiles import ai

    real = ai.complete

    def complete(*args, **kwargs):
        if kwargs.get("purpose") == "profile_review":
            raise error(ai)
        return real(*args, **kwargs)

    monkeypatch.setattr(ai, "complete", complete)
    done = run(artist)
    assert done.status == Generation.Status.REVIEW and codes(done) == ["review_missing"]
    assert not PageVersion.objects.exists()


def test_failed_hard_rules_make_no_review_call(artist, fake):
    bad = valid_profile(faq=[{"question": "Ile?", "answer": "Kosztuje 99999 zł."}])
    fake.reply = json.dumps(bad)
    done = run(artist)
    assert done.status == Generation.Status.REVIEW
    assert codes(done) == ["hard_rules"]
    assert fake.review_requests == []
    assert not AICall.objects.filter(purpose="profile_review").exists()


def test_the_review_request_holds_only_the_input_and_the_profile(artist, fake):
    run(artist)
    (request,) = fake.review_requests
    payload = json.loads(request.messages[1]["content"])
    assert set(payload) == {"source_input", "profile"}
    assert "claims_audit" not in payload["profile"]
    from apps.profiles.generator_components import INSTRUCTIONS
    from apps.quality import reviewer

    assert request.messages[0]["content"] == reviewer.INSTRUCTIONS.text()
    assert INSTRUCTIONS.text() not in json.dumps(request.messages, ensure_ascii=False)
    assert request.purpose == "profile_review" and request.messages[1]["role"] == "user"


def test_a_poster_as_the_main_photo_fails_the_photo_threshold(artist, fake):
    poster = add_material(
        artist, MaterialKind.PHOTO, flags=["poster"], checks_version=1, width=2000, height=1500
    )
    fake.reply = json.dumps(
        valid_profile(hero={**valid_profile()["hero"], "main_photo_id": poster.pk})
    )
    done = run(artist)
    assert done.status == Generation.Status.REVIEW
    assert codes(done) == ["hero_photo"]
    assert done.report["standard"]["failed"][0]["details"]["flags"] == ["poster"]


def test_a_clean_main_photo_passes(artist, fake):
    photo = add_material(artist, MaterialKind.PHOTO, flags=[], checks_version=1)
    fake.reply = json.dumps(
        valid_profile(hero={**valid_profile()["hero"], "main_photo_id": photo.pk})
    )
    assert run(artist).status == Generation.Status.READY


def test_check_standard_without_a_main_photo_and_unknown_id(artist):
    record = quality.start_generation(artist, "manual", generation.COMPONENTS)
    assert standard._hero_failure(artist, valid_profile()) is None
    stray = valid_profile(hero={**valid_profile()["hero"], "main_photo_id": 999999})
    assert standard._hero_failure(artist, stray).code == "hero_photo"
    assert standard._hero_failure(artist, valid_profile(hero={"main_photo_id": True})) is not None
    assert record.pk


# --- events -----------------------------------------------------------------------------------


def test_events_hold_only_codes(artist, fake):
    run(artist)
    passed = Event.objects.get(name="page_standard_passed")
    assert set(passed.properties) == {"generation_id"}
    fake.review = valid_review(ton=1, jezyk=2)
    run(artist)
    failed = Event.objects.get(name="page_standard_failed")
    assert set(failed.properties["codes"]) == {"score_jezyk", "score_ton"}
    assert "Opis" not in json.dumps(failed.properties)


# --- section regeneration ---------------------------------------------------------------------


def test_a_section_goes_through_the_same_check(artist, fake):
    run(artist)
    assert PageVersion.objects.count() == 1
    fake.review = valid_review(uczciwosc=3)
    record = sections.request_section(artist, "about")
    done = sections.run_section(record.pk, "about")
    assert done.status == Generation.Status.REVIEW and codes(done) == ["score_uczciwosc"]
    assert PageVersion.objects.count() == 1  # the artist keeps the current version


def test_a_passing_section_makes_a_version(artist, fake):
    run(artist)
    done = sections.run_section(sections.request_section(artist, "about").pk, "about")
    assert done.status == Generation.Status.READY and done.report["standard"]["passed"]
    assert PageVersion.objects.count() == 2


# --- publication ------------------------------------------------------------------------------


def test_a_passed_generation_can_be_published(fake):
    artist = test_publication.make_ready("zdany@example.invalid")
    assert "standard" not in [b.key for b in publication.publication_blockers(artist)]


def test_a_version_without_a_passed_standard_is_a_blocker_but_published_stays(fake):
    artist = test_publication.make_ready("stary@example.invalid")
    publication.publish(artist, notify_email=False)
    # a version made before T48: its generation has no standard result
    record = quality.start_generation(artist, "manual", generation.COMPONENTS)
    old = quality.finish_generation(
        record, valid_profile(), [], 0, Generation.Status.READY, report={"ok": True}
    )
    pages.record_generated(old)
    assert "standard" in [b.key for b in publication.publication_blockers(artist)]
    artist.refresh_from_db()
    assert artist.publication_status == "published"
    assert publication.public_page(artist.slug) is not None
    with pytest.raises(publication.PublicationRefused) as refused:
        publication.update_published(artist)
    assert [b.key for b in refused.value.blockers] == ["standard"]


def test_an_edit_counts_through_the_generation_it_came_from(fake):
    artist = test_publication.make_ready("edytowany@example.invalid")
    pages.edit_field(artist, "about", "Nowy opis ręczny.")
    assert pages.current_version(artist).generation_id is None
    assert "standard" not in [b.key for b in publication.publication_blockers(artist)]


def _pre_standard_version(artist):
    """A `gotowa` generation as it was made before T48: no standard result in its report."""
    record = quality.start_generation(artist, "manual", generation.COMPONENTS)
    old = quality.finish_generation(
        record, valid_profile(), [], 0, Generation.Status.READY, report={"ok": True}
    )
    return pages.record_generated(old)


def _blockers(artist):
    return [b.key for b in publication.publication_blockers(artist)]


def test_restoring_a_pre_standard_version_is_a_blocker(fake):
    artist = make_seed_artist()
    v1 = _pre_standard_version(artist)
    run(artist)  # v2 passes the standard
    assert "standard" not in _blockers(artist)
    restored = pages.restore(artist, v1.number)
    assert restored.generation_id == v1.generation_id
    assert not pages.standard_passed(artist, restored)
    assert "standard" in _blockers(artist)
    pages.edit_field(artist, "about", "Nowy opis ręczny.")  # an edit on top keeps the blocker
    assert "standard" in _blockers(artist)


def test_restoring_a_passed_version_stays_publishable(fake):
    artist = make_seed_artist()
    v1 = run(artist)
    _pre_standard_version(artist)
    assert "standard" in _blockers(artist)
    first = PageVersion.objects.get(generation=v1, source=PageVersion.Source.GENERATED)
    pages.edit_field(artist, "about", "Opis po pierwszej wersji.")
    pages.restore(artist, first.number)
    assert "standard" not in _blockers(artist)
    assert pages.record_generated(v1) == first  # still idempotent with a restored copy


def test_restoring_an_edit_counts_through_its_own_origin(fake):
    artist = make_seed_artist()
    _pre_standard_version(artist)
    edited = pages.edit_field(artist, "about", "Opis przed standardem.")
    run(artist)
    pages.restore(artist, edited.number)
    assert "standard" in _blockers(artist)


def test_a_restored_version_whose_origin_is_gone_is_a_blocker(fake):
    artist = make_seed_artist()
    run(artist)
    restored = pages.restore(artist, 1)
    PageVersion.objects.filter(pk=restored.pk).update(generation=None)
    assert "standard" in _blockers(artist)


def test_a_version_without_any_generation_is_a_blocker(fake):
    artist = test_publication.make_ready("bezgen@example.invalid")
    PageVersion.objects.all().update(generation=None)
    assert "standard" in [b.key for b in publication.publication_blockers(artist)]


def test_an_admin_approval_overrides_the_thresholds_and_makes_the_version(artist, fake):
    fake.review = valid_review(ton=2)
    held = run(artist)
    assert held.status == Generation.Status.REVIEW and not PageVersion.objects.exists()
    staff = get_user_model().objects.create_user(
        email="admin@example.invalid", password="x", is_staff=True
    )
    done = quality.review_generation(held, staff, "ready", "Sprawdzone ręcznie.")
    assert done.status == Generation.Status.READY
    assert GenerationReview.objects.get(generation=held).decision == "ready"
    version = pages.current_version(artist)
    assert version is not None and version.generation_id == held.pk
    assert pages.standard_passed(artist, version)


def test_the_review_queue_shows_the_standard_result(artist, fake):
    from apps.quality.admin import ReviewQueueAdmin
    from apps.quality.models import ReviewQueue

    fake.review = {
        "scores": valid_review(ton=2)["scores"],
        "problems": [
            {"dimension": "ton", "quote": "<b>x</b>", "explanation": "Zbyt <i>luźny</i>."}
        ],
    }
    held = run(artist)
    model_admin = ReviewQueueAdmin(ReviewQueue, None)
    html = str(model_admin.standard_result(held))
    assert "score_ton" in html and "ton: 2" in html
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html
    assert str(model_admin.standard_result(Generation(report=None))) == "—"


# --- the gallery rule -------------------------------------------------------------------------


def test_flagged_photos_do_not_count_towards_the_gallery(artist):
    for index in range(MIN_GALLERY_PHOTOS + 1):
        flags = ["stock"] if index < 2 else []
        add_material(artist, MaterialKind.PHOTO, flags=flags, checks_version=1)
    page = page_content_for(artist)
    assert len(page.photos) == 5 and len(page.gallery_photos) == 3
    assert page.show_gallery is False
    assert "photos" not in dict(page.sections)


def test_the_gallery_shows_only_unflagged_photos(artist):
    for index in range(MIN_GALLERY_PHOTOS + 1):
        flags = ["screenshot_or_ai"] if index == 0 else []
        add_material(artist, MaterialKind.PHOTO, flags=flags, checks_version=1)
    page = page_content_for(artist)
    assert page.show_gallery and len(page.gallery_photos) == 4
    add_material(artist, MaterialKind.PHOTO, origin_flags=["poster"], checks_version=1)
    assert len(page_content_for(artist).gallery_photos) == 4  # origin flags count too


def test_a_low_resolution_flag_alone_does_not_hide_a_photo(artist):
    for _ in range(MIN_GALLERY_PHOTOS):
        add_material(artist, MaterialKind.PHOTO, flags=["low_resolution"], checks_version=1)
    assert page_content_for(artist).show_gallery
