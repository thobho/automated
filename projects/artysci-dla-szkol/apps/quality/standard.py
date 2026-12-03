"""Page quality standard (US-3.8, D46, D59, D113, D114): may this generation become a page?

    result = check_standard(generation, profile, report, sources)

A generation is offered to the artist for publication only when all of these hold:

* the hard validator rules all passed (`report.ok`, after repair);
* the independent AI reviewer (`reviewer.review`, T43) scored at least `MIN_REVIEW_SCORE` in each
  of the six dimensions;
* the main photo, if the profile names one, passes `checks.can_be_main` (no stock, screenshot/AI
  or poster flag).

The gallery rule (at least four photos without those flags) is a display rule and lives in
`apps.profiles.content`. A generation that failed the hard rules gets no review call. A reviewer
that cannot give scores (invalid reply, AI error, cost cap, kill switch) never lets a generation
pass. The result holds codes, Polish reasons and the reviewer's problems with quotes: it is for
the admin, never for the artist, and only the codes go to events.
"""

from dataclasses import dataclass, field

from django.utils.translation import gettext as _

from apps.artists import checks
from apps.artists.models import Material, VideoFrame

from . import reviewer

MIN_REVIEW_SCORE = 4

HARD_RULES = "hard_rules"
REVIEW_MISSING = "review_missing"
HERO_PHOTO = "hero_photo"


def score_code(dimension: str) -> str:
    return f"score_{dimension}"


@dataclass
class Failure:
    code: str
    reason: str  # Polish
    details: dict = field(default_factory=dict)


@dataclass
class StandardResult:
    failures: list[Failure] = field(default_factory=list)
    scores: dict = field(default_factory=dict)
    problems: list = field(default_factory=list)
    reviewed: bool = False  # a review call was made

    @property
    def passed(self) -> bool:
        return not self.failures

    @property
    def codes(self) -> list[str]:
        return [failure.code for failure in self.failures]

    def as_dict(self) -> dict:
        """The form stored in `Generation.report["standard"]` (JSON)."""
        return {
            "passed": self.passed,
            "min_score": MIN_REVIEW_SCORE,
            "reviewed": self.reviewed,
            "scores": self.scores,
            "failed": [
                {"code": f.code, "reason": f.reason, "details": f.details} for f in self.failures
            ],
            "problems": self.problems,
        }


def _hero_item(artist, photo_id):
    """The photo or video frame the profile names as the main photo (of this artist), or None."""
    if not isinstance(photo_id, int) or isinstance(photo_id, bool):
        return None
    material = Material.objects.filter(pk=photo_id, artist=artist).first()
    if material is not None:
        return material
    return VideoFrame.objects.filter(pk=photo_id, material__artist=artist).first()


def _hero_failure(artist, profile: dict) -> Failure | None:
    photo_id = (profile.get("hero") or {}).get("main_photo_id")
    if photo_id is None:
        return None
    item = _hero_item(artist, photo_id)
    if item is not None and checks.can_be_main(item):
        return None
    flags = sorted(getattr(item, "flags", None) or []) if item is not None else []
    return Failure(
        HERO_PHOTO,
        _("Zdjęcie główne nie nadaje się na zdjęcie główne (zdjęcie stockowe, zrzut ekranu, "
          "obraz AI, plakat albo brak sprawdzenia)."),
        {"photo_id": photo_id, "flags": flags},
    )  # fmt: skip


def _review_failures(result: reviewer.ReviewResult) -> list[Failure]:
    if result.status != reviewer.OK:
        return [
            Failure(
                REVIEW_MISSING,
                _("Recenzent nie dał oceny: profil nie może przejść bez niej."),
                {"reason": result.reason},
            )
        ]
    failures = []
    for dimension in reviewer.DIMENSIONS:
        score = result.scores[dimension]
        if score < MIN_REVIEW_SCORE:
            label = reviewer.DIMENSION_LABELS[dimension]
            quotes = [p for p in result.problems if p["dimension"] == dimension]
            failures.append(
                Failure(
                    score_code(dimension),
                    _("Ocena „%(dimension)s” wynosi %(score)d (wymagane co najmniej %(min)d).")
                    % {"dimension": label, "score": score, "min": MIN_REVIEW_SCORE},
                    {"dimension": dimension, "score": score, "problems": quotes},
                )
            )
    return failures


def check_standard(generation, profile: dict, report, sources=None) -> StandardResult:
    """Check one generation. Makes the one review call itself, and only when the hard rules
    passed. `sources` is accepted for the validator's context; the checks here do not need it."""
    result = StandardResult()
    if not report.ok:
        result.failures.append(
            Failure(
                HARD_RULES,
                _("Profil nie spełnia twardych reguł nawet po poprawkach."),
                {"hard": len(report.hard)},
            )
        )
        return result  # no review call for a profile that already failed
    artist = generation.artist
    try:
        review = reviewer.review(artist, profile, generation=generation)
    except reviewer.ReviewStop as stop:
        review = reviewer.ReviewResult(reviewer.MISSING, str(stop))
    result.reviewed = True
    result.scores = review.scores
    result.problems = review.problems
    result.failures += _review_failures(review)
    hero = _hero_failure(artist, profile)
    if hero is not None:
        result.failures.append(hero)
    return result


def announce(generation, result: StandardResult) -> None:
    """Record `page_standard_passed` / `page_standard_failed` (ids and threshold codes only)."""
    from apps.analytics import services as analytics

    if result.passed:
        analytics.track("page_standard_passed", obj=generation, generation_id=generation.pk)
    else:
        analytics.track(
            "page_standard_failed", obj=generation, generation_id=generation.pk, codes=result.codes
        )
