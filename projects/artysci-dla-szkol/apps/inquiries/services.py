"""Inquiry drafts (US-5.1, D19, D9): the validation rules, saving a draft, and the session
stash that keeps an anonymous visitor's values across login or registration.

The stash holds nothing in the database tables of this app: personal data of an anonymous
visitor stays in their own session until they are logged in as a confirmed institution member
(then `save_draft()` writes the real draft and the stash is dropped)."""

from __future__ import annotations

from datetime import date, time, timedelta
from time import time as epoch_now
from typing import Any

from django.conf import settings
from django.core.paginator import Page, Paginator
from django.db import transaction
from django.db.models import Count, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts import services as accounts
from apps.accounts.roles import can_create_inquiry
from apps.analytics import services as analytics
from apps.artists.models import Artist, Offer, PublicationStatus
from apps.institutions import services as institution_services
from apps.institutions.models import Institution, InstitutionMember
from apps.notifications.models import Kind
from apps.notifications.services import notify
from apps.profiles import publication
from apps.profiles.models import PublishedPage

from .models import (
    MAX_CHILDREN,
    DateKind,
    Inquiry,
    InquiryRecipient,
    InquiryStatus,
    RecipientStatus,
)

MAX_ARTISTS = 3  # D19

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


class SendRefused(Exception):
    """The inquiry cannot be sent or the artists cannot be chosen; `message` is Polish and safe
    to show. Nothing was changed."""

    def __init__(self, message):
        super().__init__(str(message))
        self.message = message


def resolve_artists(slugs) -> list[Artist]:
    """1 to MAX_ARTISTS distinct published artists, in the order given (D19). The server's own
    check: the browser limit is only a convenience."""
    slugs = list(slugs)
    if not slugs:
        raise SendRefused(_("Wybierz co najmniej jednego artystę."))
    if len(slugs) > MAX_ARTISTS:
        raise SendRefused(_("Zapytanie możesz wysłać najwyżej do 3 artystów naraz."))
    if len(set(slugs)) != len(slugs):
        raise SendRefused(_("Ten sam artysta został wybrany więcej niż raz."))
    found = {a.slug: a for a in Artist.objects.published().filter(slug__in=slugs)}
    if any(slug not in found for slug in slugs):
        raise SendRefused(
            _("Wybrany artysta nie jest już dostępny w katalogu. Wybierz innych artystów.")
        )
    return [found[slug] for slug in slugs]


@transaction.atomic
def save_draft(
    member: InstitutionMember, artist: Artist | list[Artist], values: dict[str, Any]
) -> Inquiry:
    """Store a validated draft owned by the member's institution (status draft, one recipient
    row per artist). The caller has already run `rule_errors()` and `resolve_artists()`."""
    artists = [artist] if isinstance(artist, Artist) else list(artist)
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
    InquiryRecipient.objects.bulk_create(
        [InquiryRecipient(inquiry=inquiry, artist=a) for a in artists]
    )
    return inquiry


def send(user, inquiry_id: int) -> Inquiry | None:
    """Send the user's institution's draft to its artists (US-5.2): `draft` -> `new` with a sent
    time, one e-mail per recipient (catalog type 5) and one analytics event, in one transaction.

    Returns None when the inquiry is not the user's institution's (the view gives 404). A repeated
    call on an already sent inquiry changes and sends nothing and returns it. Raises
    `SendRefused` (nothing changed) for an unconfirmed e-mail, a wrong number of artists, an
    artist who is no longer published, or a date that has passed meanwhile."""
    member = institution_services.member_for(user)
    if member is None or not can_create_inquiry(user):
        return None
    with transaction.atomic():
        inquiry = (
            Inquiry.objects.select_for_update()
            .filter(pk=inquiry_id, institution_id=member.institution_id)
            .first()
        )
        if inquiry is None:
            return None
        if inquiry.status != InquiryStatus.DRAFT:
            return inquiry
        if not user.is_confirmed:
            raise SendRefused(_("Potwierdź adres e-mail, zanim wyślesz zapytanie."))
        recipients = list(inquiry.recipients.select_related("artist__user").order_by("pk"))
        artists = [r.artist for r in recipients]
        if not 1 <= len(artists) <= MAX_ARTISTS:
            raise SendRefused(_("Zapytanie możesz wysłać do 1–3 artystów."))
        live = set(
            Artist.objects.published()
            .filter(pk__in=[a.pk for a in artists], user__is_active=True)
            .values_list("pk", flat=True)
        )
        for artist in artists:
            if artist.pk not in live:
                raise SendRefused(
                    _("Artysta „%(name)s” nie jest już dostępny w katalogu. Nic nie wysłano.")
                    % {"name": artist.name}
                )
        errors = rule_errors(
            {
                "date_kind": inquiry.date_kind,
                "date_from": inquiry.date_from,
                "date_to": inquiry.date_to,
                "children_count": inquiry.children_count,
                "offer": inquiry.offer_id,
            },
            artists[0],
        )
        if errors:
            raise SendRefused(next(iter(errors.values())))
        now = timezone.now()
        inquiry.status = InquiryStatus.NEW
        inquiry.sent_at = inquiry.updated_at = now
        inquiry.save(update_fields=["status", "sent_at", "updated_at"])
        url = f"{settings.SITE_URL}{reverse('inquiries:received', args=[inquiry.pk])}"
        for recipient in recipients:
            notify(
                Kind.NEW_INQUIRY,
                f"new_inquiry:{recipient.pk}",
                recipient.artist.user,
                {"cta_url": url, "artist_count": len(artists)},
            )
        analytics.track(
            "inquiry_sent",
            actor=user,
            obj=inquiry,
            inquiry_id=inquiry.pk,
            artist_count=len(artists),
        )
    return inquiry


def sent_for(user, inquiry_id: int) -> Inquiry | None:
    """A sent inquiry of the user's own institution (for the confirmation page), else None."""
    inquiry = draft_for(user, inquiry_id)
    if inquiry is None or inquiry.status == InquiryStatus.DRAFT:
        return None
    return inquiry


def contacts_of(inquiry: Inquiry) -> list[tuple[Artist, str]]:
    """Each recipient and the contact revealed to the institution (D9): the artist's account
    e-mail. Call only for an inquiry that `sent_for()` returned; this is the one place a contact
    leaves the artist's account."""
    return [(a, a.user.email) for a in _artists(inquiry, with_user=True)]


INBOX_PAGE_SIZE = 20


def _received_row(user, inquiry_id: int) -> InquiryRecipient | None:
    return (
        InquiryRecipient.objects.select_related("inquiry__institution", "inquiry__offer", "artist")
        .filter(inquiry_id=inquiry_id, artist__user=user)
        .exclude(inquiry__status=InquiryStatus.DRAFT)
        .first()
    )


def received_for(user, inquiry_id: int) -> tuple[Inquiry, Artist] | None:
    """A sent inquiry and the artist of `user` among its recipients, else None (404). Does not
    mark it as read (see `open_received`)."""
    row = _received_row(user, inquiry_id)
    return (row.inquiry, row.artist) if row else None


def open_received(user, inquiry_id: int) -> InquiryRecipient | None:
    """The recipient row of `user` for a sent inquiry (with inquiry, institution and artist), or
    None (404). The first call sets `read_at`; later calls leave it alone, so a repeated GET is
    harmless. The conditional UPDATE keeps the first time even for two parallel requests."""
    row = _received_row(user, inquiry_id)
    if row is None:
        return None
    if row.read_at is None:
        now = timezone.now()
        InquiryRecipient.objects.filter(pk=row.pk, read_at__isnull=True).update(read_at=now)
        row.read_at = now
    return row


def inbox_for(user, *, status: str | None = None, page: int | str | None = 1) -> Page:
    """The artist's inbox: sent inquiries (never drafts) they are a recipient of, newest sent
    first, 20 per page. Each item is an `InquiryRecipient` with `inquiry` and
    `inquiry.institution` loaded, and `artist_count` annotated: a fixed number of queries
    (the page count, the page rows) whatever the page holds. `status` filters by the artist's own
    status; an unknown value filters nothing."""
    rows = (
        InquiryRecipient.objects.filter(artist__user=user)
        .exclude(inquiry__status=InquiryStatus.DRAFT)
        .select_related("inquiry__institution")
        .annotate(artist_count=Count("inquiry__recipients"))
        .order_by("-inquiry__sent_at", "-inquiry_id")
    )
    if status in RecipientStatus.values:
        rows = rows.filter(status=status)
    return Paginator(rows, INBOX_PAGE_SIZE).get_page(page)


def unread_count(user) -> int | None:
    """How many sent inquiries the artist has not opened, or None when `user` has no artist
    record (the navigation shows the inbox link only for a number). One query."""
    unread = (
        InquiryRecipient.objects.filter(artist=OuterRef("pk"), read_at__isnull=True)
        .exclude(inquiry__status=InquiryStatus.DRAFT)
        .order_by()
        .values("artist")
        .annotate(n=Count("pk"))
        .values("n")
    )
    return (
        Artist.objects.filter(user=user)
        .annotate(unread=Coalesce(Subquery(unread), 0))
        .values_list("unread", flat=True)
        .first()
    )


def recipient_count(inquiry: Inquiry) -> int:
    return inquiry.recipients.count()


def _artists(inquiry: Inquiry, *, with_user: bool = False) -> list[Artist]:
    related = "artist__user" if with_user else "artist"
    return [r.artist for r in inquiry.recipients.select_related(related).order_by("pk")]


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
    return _artists(inquiry)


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


# --- seed data --------------------------------------------------------------------------------

#: Synthetic inquiries for `make seed`: one draft and two sent ones (US-5.2 demo). Children
#: stay between 20 and 60, notes are generic Polish room notes without any names.
SEED_INQUIRIES = (
    {
        "member": 1,
        "artists": (1,),
        "status": InquiryStatus.DRAFT,
        "date_kind": DateKind.SPECIFIC,
        "days_ahead": 14,
        "children_count": 24,
        "age_group": "grades_0_3",
        "classes": "klasy 1-3",
        "approx_hour": time(9, 30),
        "budget_pln": 700,
        "notes": "Sala z projektorem i tablicą; prosimy o wcześniejsze przybycie.",
    },
    {
        "member": 2,
        "artists": (2,),
        "status": InquiryStatus.NEW,
        "date_kind": DateKind.RANGE,
        "days_ahead": 28,
        "range_days": 2,
        "children_count": 36,
        "age_group": "grades_4_6",
        "classes": "klasy 4-6",
        "approx_hour": None,
        "budget_pln": 900,
        "notes": "Potrzebny dostęp do prądu i nagłośnienia w sali.",
    },
    {
        "member": 3,
        "artists": (1, 2, 3),
        "status": InquiryStatus.NEW,
        "date_kind": DateKind.SPECIFIC,
        "days_ahead": 42,
        "children_count": 48,
        "age_group": "grades_7_8",
        "classes": "klasy 7-8",
        "approx_hour": time(10, 0),
        "budget_pln": 1500,
        "notes": "Zajęcia w auli; uczniowie siedzą w rzędach.",
    },
)


def _seed_member(number: int) -> InstitutionMember | None:
    return (
        InstitutionMember.objects.select_related("institution", "user")
        .filter(user__email=f"szkola{number:02d}@{accounts.SEED_DOMAIN}")
        .first()
    )


def _published_seed_artist(number: int) -> Artist | None:
    """A seeded artist marked published for the demo, or None when it is missing or withdrawn.

    The seed writes the status directly on purpose: `publication.publish()` sends a notification
    (and needs a generated profile, offers and statements), while seeding must queue no e-mail.
    """
    artist = Artist.objects.filter(
        user__email=f"artysta{number:02d}@{accounts.SEED_DOMAIN}"
    ).first()
    if artist is None or artist.publication_status == PublicationStatus.WITHDRAWN:
        return None
    if artist.publication_status != PublicationStatus.PUBLISHED:
        artist.publication_status = PublicationStatus.PUBLISHED
        artist.published_at = timezone.now()
        fields = ["publication_status", "published_at"]
        if not artist.slug:
            artist.slug = publication.generate_slug(artist.name)
            fields.append("slug")
        artist.save(update_fields=fields)
    return artist


def seed_inquiries() -> int:
    """Three synthetic inquiries from seeded institution members to seeded published artists
    (idempotent; run after `seed_users`, `seed_artists` and `seed_members`). Returns how many
    were created. It writes the rows directly: no send service and no notification is called, so
    the seed queues no e-mail."""
    created = 0
    now = timezone.now()
    start = today()
    for spec in SEED_INQUIRIES:
        member = _seed_member(spec["member"])
        if member is None:
            continue
        artists = [_published_seed_artist(number) for number in spec["artists"]]
        if any(artist is None for artist in artists):
            continue
        if Inquiry.objects.filter(author=member.user, notes=spec["notes"]).exists():
            continue
        date_from = start + timedelta(days=spec["days_ahead"])
        date_to = date_from + timedelta(days=spec["range_days"]) if spec.get("range_days") else None
        inquiry = Inquiry.objects.create(
            institution=member.institution,
            author=member.user,
            status=spec["status"],
            date_kind=spec["date_kind"],
            date_from=date_from,
            date_to=date_to,
            approx_hour=spec.get("approx_hour"),
            place=default_place(member.institution),
            children_count=spec["children_count"],
            age_group=spec["age_group"],
            classes=spec["classes"],
            budget_pln=spec.get("budget_pln"),
            notes=spec["notes"],
            sent_at=None if spec["status"] == InquiryStatus.DRAFT else now,
        )
        InquiryRecipient.objects.bulk_create(
            [InquiryRecipient(inquiry=inquiry, artist=artist) for artist in artists]
        )
        created += 1
    return created
