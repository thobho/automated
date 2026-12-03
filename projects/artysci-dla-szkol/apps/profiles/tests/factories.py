"""Test data for the profile generator: a seed artist with ready materials (synthetic text only,
D12: no copies of real artists' materials) and a profile JSON that matches the v0.2 schema."""

from apps.accounts.tests.conftest import make_artist
from apps.artists.models import Artist, Material, Offer, ScanStatus, VideoFrame
from apps.profiles import ai
from apps.trust import services as trust
from apps.trust.models import LegalDocument

SITE_EMAIL = "kontakt@example.invalid"


def valid_profile(**overrides) -> dict:
    profile = {
        "hero": {
            "headline": "Teatr Kwiatki",
            "subheadline": "Spektakle dla przedszkoli i klas młodszych",
            "main_photo_id": None,
            "button_label": "Sprawdź termin",
        },
        "facts": [{"label": "Czas", "value": "45 min"}],
        "description": {"paragraphs": ["Opis testowy."]},
        "schools": {
            "headline": "Dla szkół i przedszkoli",
            "points": ["Dopasowanie do wieku"],
            "age_range": "4–9 lat",
            "requirements": [],
        },
        "offers": [],
        "gallery": {"photo_ids": [], "video_ids": [], "captions": []},
        "testimonials": [],
        "faq": [{"question": "Ile trwa spektakl?", "answer": "45 minut."}],
        "theme": "cream_green",
        "seo": {"title": "Teatr Kwiatki", "description": "Spektakle dla dzieci."},
        "gaps": [],
        "claims_audit": [{"claim": "45 min", "source": "questionnaire", "source_id": None}],
    }
    profile.update(overrides)
    return profile


def allow_materials(artist: Artist) -> None:
    """The artist confirms the rights to their materials (a current statement)."""
    if trust.current(LegalDocument.Kind.MATERIAL_RIGHTS) is None:
        trust.publish(LegalDocument.Kind.MATERIAL_RIGHTS, "Treść testowa", material=True)
    trust.make_statement(artist, LegalDocument.Kind.MATERIAL_RIGHTS)


def make_seed_artist(email="artysta.seed@example.invalid", *, consent=True) -> Artist:
    user = make_artist(email)
    artist = Artist.objects.get(user=user)
    artist.name = "Teatr Kwiatki"
    artist.artist_type = "theatre"
    artist.city = "Wrocław"
    artist.q_age_from, artist.q_age_to = 4, 9
    artist.q_duration_minutes = 45
    artist.q_tech_room = f"Sala min. 20 m2, kontakt {SITE_EMAIL}"
    artist.save()
    Offer.objects.create(
        artist=artist, title="Kwiatowa opowieść", description="Spektakl interaktywny.",
        price_pln=1200,
    )  # fmt: skip
    if consent:
        allow_materials(artist)
    return artist


def add_material(artist: Artist, kind: str, **fields) -> Material:
    fields.setdefault("status", ScanStatus.READY)
    return Material.objects.create(artist=artist, kind=kind, **fields)


PASSED_REPORT = {"ok": True, "hard": [], "soft": [], "standard": {"passed": True}}
DIMENSIONS = ("wiernosc", "kompletnosc", "przydatnosc", "jezyk", "ton", "uczciwosc")


def valid_review(**scores) -> dict:
    """A reviewer reply (T43 schema) with every score 5 unless overridden."""
    return {"scores": {name: 5 for name in DIMENSIONS} | scores, "problems": []}


class FakeWithReview(ai.FakeClient):
    """A fake client for the whole pipeline: the reviewer's call (purpose `profile_review`) gets
    `self.review` (all fives by default) and is kept in `review_requests`; `requests` and `reply`
    are only about the generator's own calls, as before the reviewer existed."""

    def __init__(self, *, review=None, **kwargs):
        self.review = review if review is not None else valid_review()
        self.review_requests = []
        super().__init__(**kwargs)

    @property
    def reply(self):
        return self._generator_reply

    @reply.setter
    def reply(self, value):
        self._generator_reply = value
        self._wrapped = with_review(value, lambda: self.review) if value is not None else None

    def _send(self, request):
        if request.purpose == "profile_review":
            self.review_requests.append(request)
        saved = self._generator_reply
        self._generator_reply = self._wrapped
        try:
            return super()._send(request)
        finally:
            self._generator_reply = saved
            if request.purpose == "profile_review":
                self.requests.remove(request)


def with_review(reply, review=None):
    """A fake-client reply function: the reviewer's call (purpose `profile_review`) gets `review`
    (a dict, default all fives), every other call gets `reply` (a string or a function)."""
    import json

    def pick(request):
        if request.purpose == "profile_review":
            chosen = review() if callable(review) else review
            return json.dumps(chosen if chosen is not None else valid_review())
        return reply(request) if callable(reply) else reply

    return pick


def add_frame(material: Material, **fields) -> VideoFrame:
    fields.setdefault("storage_key", f"private/frames/{material.pk}.jpg")
    fields.setdefault("checks_version", 1)
    return VideoFrame.objects.create(material=material, **fields)
