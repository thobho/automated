"""Inquiry drafts (US-5.1, D19, D9): the validation rules, saving a draft, and the session
stash that keeps an anonymous visitor's values across login or registration.

The stash holds nothing in the database tables of this app: personal data of an anonymous
visitor stays in their own session until they are logged in as a confirmed institution member
(then `save_draft()` writes the real draft and the stash is dropped)."""

from __future__ import annotations

from datetime import date, time, timedelta
from time import time as epoch_now
from typing import Any

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.artists.models import Artist, Offer
from apps.institutions import services as institution_services
from apps.institutions.models import Institution, InstitutionMember
from apps.profiles.models import PublishedPage

from .models import MAX_CHILDREN, DateKind, Inquiry, InquiryRecipient

STASH_KEY = "inquiry_drafts"
STASHED_AT = "_stashed_at"
# Long enough to log in or register (with a wait for the e-mail), short enough that a stash
# left on a shared computer does not prefill the form for the next person the same day.
STASH_TTL = timedelta(hours=2)

# Fields a draft consists of (the form fields); the stash and the rules use this list.
FIELDS = (
    "date_kind",
    "date_from",
    "date_to",
    "approx_hour",
    "place",
    "children_count",
    "age_group",
    "classes",
    "offer",
    "budget_pln",
    "notes",
)


def today() -> date:
    """Today in Europe/Warsaw (settings.TIME_ZONE)."""
    return timezone.localdate()


def published_artist(slug: str) -> Artist | None:
    """The artist behind a public slug, or None for drafts, withdrawn pages and unknown slugs."""
    return Artist.objects.published().filter(slug=slug).first()


def published_offers(artist: Artist) -> list[Offer]:
    """The offers shown on the artist's public page, in the artist's order. The publication
    snapshot stores offers without ids, so an offer counts as published when its title is on the
    snapshot: offers added or renamed after the last publication are not offered."""
    page = PublishedPage.objects.filter(artist=artist).first()
    if page is None:
        return []
    titles = {item["title"] for item in page.data.get("offers", [])}
    return list(Offer.objects.filter(artist=artist, title__in=titles))


def default_place(institution: Institution) -> str:
    return f"{institution.name}, {institution.locality}"[:300]


def rule_errors(values: dict[str, Any], artist: Artist, *, now: date | None = None) -> dict:
    """Business rules on already-parsed values. Returns {field: Polish message}."""
    errors: dict[str, Any] = {}
    now = now or today()
    kind = values.get("date_kind")
    start, end = values.get("date_from"), values.get("date_to")
    if kind in (DateKind.SPECIFIC, DateKind.RANGE):
        if start is None:
            errors["date_from"] = _("Podaj datę.")
        elif start < now:
            errors["date_from"] = _("Data nie może być z przeszłości.")
    if kind == DateKind.RANGE:
        if end is None:
            errors["date_to"] = _("Podaj koniec przedziału.")
        elif start is not None and end < start:
            errors["date_to"] = _("Koniec przedziału nie może być przed jego początkiem.")
    count = values.get("children_count")
    if count is None or not 1 <= count <= MAX_CHILDREN:
        errors["children_count"] = _("Podaj liczbę dzieci od 1 do %(max)d.") % {"max": MAX_CHILDREN}
    offer = values.get("offer")
    if offer is not None and offer not in {o.pk for o in published_offers(artist)}:
        errors["offer"] = _("Wybierz ofertę z repertuaru tego artysty.")
    return errors


def clean_dates(values: dict[str, Any]) -> dict[str, Any]:
    """Drop the dates that do not belong to the chosen kind ("elastycznie" has none)."""
    values = dict(values)
    kind = values.get("date_kind")
    if kind == DateKind.FLEXIBLE:
        values["date_from"] = values["date_to"] = None
    elif kind == DateKind.SPECIFIC:
        values["date_to"] = None
    return values


@transaction.atomic
def save_draft(member: InstitutionMember, artist: Artist, values: dict[str, Any]) -> Inquiry:
    """Store a validated draft owned by the member's institution (status draft, one recipient).
    The caller has already run `rule_errors()`."""
    values = clean_dates(values)
    inquiry = Inquiry.objects.create(
        institution=member.institution,
        author=member.user,
        date_kind=values["date_kind"],
        date_from=values.get("date_from"),
        date_to=values.get("date_to"),
        approx_hour=values.get("approx_hour"),
        place=values["place"],
        children_count=values["children_count"],
        age_group=values.get("age_group") or "",
        classes=values.get("classes") or "",
        offer_id=values.get("offer"),
        budget_pln=values.get("budget_pln"),
        notes=values.get("notes") or "",
    )
    InquiryRecipient.objects.create(inquiry=inquiry, artist=artist)
    return inquiry


def draft_for(user, inquiry_id: int) -> Inquiry | None:
    """The draft if the user belongs to the owning institution, else None (the view gives 404)."""
    member = institution_services.member_for(user)
    if member is None:
        return None
    return (
        Inquiry.objects.select_related("institution", "offer")
        .filter(pk=inquiry_id, institution_id=member.institution_id)
        .first()
    )


def recipients_of(inquiry: Inquiry) -> list[Artist]:
    return [r.artist for r in inquiry.recipients.select_related("artist")]


# --- the session stash --------------------------------------------------------------------------


def _to_json(values: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for field in FIELDS:
        value = values.get(field)
        out[field] = value.isoformat() if isinstance(value, date | time) else value
    return out


def stash(session, slug: str, values: dict[str, Any], *, now: float | None = None) -> None:
    """Keep the values of a valid form in the visitor's session, per artist slug, with the time
    they were kept (`stashed()` ignores them after STASH_TTL)."""
    drafts = dict(session.get(STASH_KEY, {}))
    drafts[slug] = {**_to_json(values), STASHED_AT: now if now is not None else epoch_now()}
    session[STASH_KEY] = drafts


def stashed(session, slug: str, *, now: float | None = None) -> dict[str, Any] | None:
    """The values kept for this slug as strings, ready to be the form's initial data. Values
    older than STASH_TTL are not returned: on a shared school computer the next person to log
    in should not get what someone else typed hours ago."""
    saved = session.get(STASH_KEY, {}).get(slug)
    if not saved:
        return None
    now = now if now is not None else epoch_now()
    if now - saved.get(STASHED_AT, 0) > STASH_TTL.total_seconds():
        return None
    return {k: ("" if saved.get(k) is None else saved[k]) for k in FIELDS}


def drop_stash(session, slug: str) -> None:
    drafts = dict(session.get(STASH_KEY, {}))
    if drafts.pop(slug, None) is not None:
        session[STASH_KEY] = drafts
