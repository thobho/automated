"""Inquiry drafts (US-5.1, D19, D9): the validation rules, saving a draft, and the session
stash that keeps an anonymous visitor's values across login or registration.

The stash holds nothing in the database tables of this app: personal data of an anonymous
visitor stays in their own session until they are logged in as a confirmed institution member
(then `save_draft()` writes the real draft and the stash is dropped)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time, timedelta
from decimal import Decimal
from time import time as epoch_now
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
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
from apps.notifications.models import Kind, OutboxEmail
from apps.notifications.rendering import preview
from apps.notifications.services import notify
from apps.profiles import publication
from apps.profiles.models import PublishedPage
from apps.trust import services as trust

from .models import (
    MAX_CHILDREN,
    MAX_MESSAGE_LENGTH,
    BillingForm,
    DateKind,
    DeclineReason,
    Inquiry,
    InquiryRecipient,
    InquiryStatus,
    Message,
    RecipientDecline,
    RecipientOffer,
    RecipientStatus,
    Side,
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


def preselected_offer(artist: Artist, raw: str | None) -> int | None:
    """The offer named by the public page's "Zapytaj o tę ofertę" link (`?oferta=<id>`, US-3.5),
    or None. Only a published offer of this artist counts; anything else (unknown id, another
    artist's or an unpublished offer, not a number) is ignored without an error."""
    if not raw or not (raw.isascii() and raw.isdigit()) or len(raw) > 18:
        return None
    offer_id = int(raw)
    return offer_id if offer_id in {o.pk for o in published_offers(artist)} else None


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


# --- message threads (US-5.6) ---------------------------------------------------------------------

THREAD_WINDOW = timedelta(minutes=15)  # D27: at most one thread e-mail per person per 15 minutes


class MessageInvalid(Exception):
    """The message text is not allowed. `message` is Polish and safe to show at the field."""

    def __init__(self, message):
        super().__init__(str(message))
        self.message = message


@dataclass
class Thread:
    recipient: InquiryRecipient
    side: str  # the viewer's side: Side.INSTITUTION or Side.ARTIST
    messages: list[Message]


def message_error(body: str):
    """The Polish error for a message body (already stripped), or None when it is fine."""
    if not body:
        return _("Napisz wiadomość.")
    if len(body) > MAX_MESSAGE_LENGTH:
        return _("Wiadomość może mieć najwyżej %(max)d znaków.") % {"max": MAX_MESSAGE_LENGTH}
    return None


def _thread_row(user, inquiry_id: int, recipient_id: int, *, lock: bool = False):
    """(recipient row, viewer's side) when `user` is the recipient artist or a confirmed member of
    the sending institution and the inquiry was sent; else None (404). Artists of the same
    inquiry never match each other's rows."""
    if not getattr(user, "is_authenticated", False):
        return None
    rows = InquiryRecipient.objects.select_related(
        "inquiry__institution", "inquiry__author", "artist__user"
    )
    if lock:
        rows = rows.select_for_update(of=("self",))
    row = (
        rows.filter(pk=recipient_id, inquiry_id=inquiry_id)
        .exclude(inquiry__status=InquiryStatus.DRAFT)
        .first()
    )
    if row is None:
        return None
    if row.artist.user_id == user.pk:
        return row, Side.ARTIST
    member = institution_services.member_for(user)
    if (
        member is not None
        and user.is_confirmed
        and member.institution_id == row.inquiry.institution_id
    ):
        return row, Side.INSTITUTION
    return None


def thread_for(user, inquiry_id: int, recipient_id: int) -> Thread | None:
    """One thread (one institution and one artist) with its messages in time order, or None for
    anyone who is not a party to it, another artist of the inquiry, and a draft (404)."""
    found = _thread_row(user, inquiry_id, recipient_id)
    if found is None:
        return None
    row, side = found
    messages = list(row.messages.order_by("created_at", "pk"))
    return Thread(recipient=row, side=side, messages=messages)


def thread_url(recipient: InquiryRecipient, *, absolute: bool = False) -> str:
    path = reverse("inquiries:thread", args=[recipient.inquiry_id, recipient.pk])
    return f"{settings.SITE_URL}{path}" if absolute else path


def post_message(user, inquiry_id: int, recipient_id: int, body: str) -> Message | None:
    """Store a message in a thread and e-mail the other side (grouped, D27). None = 404.
    Raises `MessageInvalid` for an empty or too long text; nothing is saved or queued then.
    The recipient row is locked, so two parallel posts cannot both open a new e-mail window."""
    body = (body or "").strip()
    with transaction.atomic():
        found = _thread_row(user, inquiry_id, recipient_id, lock=True)
        if found is None:
            return None
        row, side = found
        error = message_error(body)
        if error:
            raise MessageInvalid(error)
        message = Message.objects.create(
            recipient=row, sender=user, side=side, body=body, created_at=timezone.now()
        )
        _notify_thread(row, message)
    return message


def _sender_name(row: InquiryRecipient, side: str) -> str:
    return row.inquiry.institution.name if side == Side.INSTITUTION else row.artist.name


def _thread_receivers(row: InquiryRecipient, side: str) -> list:
    if side == Side.INSTITUTION:
        return [row.artist.user]
    return _institution_users(row.inquiry)  # the author; every member when the account is gone


def _thread_key(row: InquiryRecipient, user, first_id: int, part: str) -> str:
    return f"thread:{row.pk}:{user.pk}:{first_id}:{part}"


def _window_first_message(row: InquiryRecipient, user) -> Message | None:
    """The message that opened the latest e-mail window for this thread and person, or None."""
    sent = (
        OutboxEmail.objects.filter(
            kind=Kind.THREAD_MESSAGE,
            event_key__startswith=f"thread:{row.pk}:{user.pk}:",
            event_key__endswith=":first",
        )
        .order_by("-pk")
        .first()
    )
    if sent is None:
        return None
    first_id = int(sent.event_key.split(":")[3])
    return Message.objects.filter(pk=first_id, recipient=row).first()


def _notify_thread(row: InquiryRecipient, message: Message) -> None:
    """D27, per thread and receiving person: the first message after a quiet period is e-mailed at
    once and opens a 15-minute window; messages inside it are covered by one more e-mail at the end
    of the window (a deferred job; `send_thread_digest` sends nothing when none came)."""
    from apps.core import jobs

    from . import tasks

    for user in _thread_receivers(row, message.side):
        first = _window_first_message(row, user)
        if first is None or message.created_at >= first.created_at + THREAD_WINDOW:
            _send_thread_email(row, user, message.side, message, message, 1, "first")
            continue
        transaction.on_commit(
            lambda user=user, first=first: jobs.enqueue(
                tasks.send_thread_digest,
                idempotency_key=f"inquiries.thread.{row.pk}.{user.pk}.{first.pk}",
                schedule_at=first.created_at + THREAD_WINDOW,
                recipient_id=row.pk,
                user_id=user.pk,
                first_message_id=first.pk,
            )
        )


def _send_thread_email(row, user, side, first, latest, count: int, part: str):
    return notify(
        Kind.THREAD_MESSAGE,
        _thread_key(row, user, first.pk, part),
        user,
        {
            "cta_url": thread_url(row, absolute=True),
            "sender_name": _sender_name(row, side),
            "count": count,
            "preview": preview(latest.body, limit=200),
        },
    )


def send_thread_digest(recipient_id: int, user_id: int, first_message_id: int):
    """The second e-mail of a window: the messages after the first one, up to its 15 minutes.
    Returns the outbox record, or None when there are none or it was already sent."""
    first = (
        Message.objects.select_related(
            "recipient__inquiry__institution", "recipient__inquiry__author", "recipient__artist"
        )
        .filter(pk=first_message_id, recipient_id=recipient_id)
        .first()
    )
    user = get_user_model().objects.filter(pk=user_id).first()
    if first is None or user is None:
        return None
    later = Message.objects.filter(
        recipient_id=recipient_id,
        side=first.side,
        pk__gt=first.pk,
        created_at__lte=first.created_at + THREAD_WINDOW,
    ).order_by("pk")
    count = later.count()
    if count == 0:
        return None
    return _send_thread_email(first.recipient, user, first.side, first, later.last(), count, "rest")


# --- the artist's answer (US-5.4) -----------------------------------------------------------------

OFFER_VALID_DAYS = 14
MAX_PRICE = Decimal("10000000")

#: the artist's statement ("faktura" / "rachunek", US-8.2) -> the closest billing form of an offer
_STATEMENT_TO_BILLING = {"faktura": BillingForm.VAT_INVOICE, "rachunek": BillingForm.BILL}


class AnswerRefused(Exception):
    """The artist cannot answer (already answered). `message` is Polish and safe to show."""

    def __init__(self, message):
        super().__init__(str(message))
        self.message = message


class AnswerInvalid(Exception):
    """The values break a rule; `errors` is {field: Polish message}. Nothing was saved."""

    def __init__(self, errors: dict):
        super().__init__(", ".join(errors))
        self.errors = errors


def default_valid_until() -> date:
    return today() + timedelta(days=OFFER_VALID_DAYS)


def default_billing_form(artist: Artist) -> str:
    """The billing form the artist declared in their statement (US-8.2), mapped to an offer's
    billing form; empty when they declared none. The artist can change it."""
    for statement in trust.current_statements(artist):
        if statement.kind == trust.Kind.BILLING_FORM:
            return _STATEMENT_TO_BILLING.get(statement.billing_form, "")
    return ""


def offer_errors(values: dict[str, Any], *, now: date | None = None) -> dict:
    """Business rules of an offer on parsed values. Returns {field: Polish message}."""
    now = now or today()
    errors: dict[str, Any] = {}
    price = values.get("price_pln")
    if price is None or price <= 0:
        errors["price_pln"] = _("Cena brutto musi być większa od zera.")
    elif price > MAX_PRICE or price != price.quantize(Decimal("0.01")):
        errors["price_pln"] = _("Podaj cenę w złotych z najwyżej dwoma miejscami po przecinku.")
    if values.get("billing_form") not in BillingForm.values:
        errors["billing_form"] = _("Wybierz formę rozliczenia.")
    if not (values.get("includes") or "").strip():
        errors["includes"] = _("Napisz, co obejmuje cena.")
    proposed = values.get("proposed_date")
    if proposed is not None and proposed < now:
        errors["proposed_date"] = _("Proponowany termin nie może być z przeszłości.")
    valid_until = values.get("valid_until")
    if valid_until is None:
        errors["valid_until"] = _("Podaj, do kiedy oferta jest ważna.")
    elif valid_until < now:
        errors["valid_until"] = _("Data ważności nie może być z przeszłości.")
    return errors


def decline_errors(values: dict[str, Any]) -> dict:
    errors: dict[str, Any] = {}
    if values.get("reason") not in DeclineReason.values:
        errors["reason"] = _("Wybierz powód odmowy.")
    return errors


def _answerable(user, inquiry_id: int) -> InquiryRecipient | None:
    """The user's own recipient row of a sent inquiry, locked for the answer (None = 404)."""
    return (
        InquiryRecipient.objects.select_for_update(of=("self",))
        .select_related("inquiry__institution", "artist")
        .filter(inquiry_id=inquiry_id, artist__user=user)
        .exclude(inquiry__status=InquiryStatus.DRAFT)
        .first()
    )


def _already_answered() -> AnswerRefused:
    return AnswerRefused(_("Na to zapytanie już odpowiedziałeś. Odpowiedzi nie można zmienić."))


def _institution_users(inquiry: Inquiry) -> list:
    """Who hears about an answer: the author; when that account is gone, every member."""
    if inquiry.author_id is not None:
        return [inquiry.author]
    members = InstitutionMember.objects.filter(institution_id=inquiry.institution_id)
    return [m.user for m in members.select_related("user").order_by("pk")]


def _response_hours(inquiry: Inquiry, now) -> float:
    start = inquiry.sent_at or inquiry.created_at
    return round(max((now - start).total_seconds(), 0) / 3600, 1)


def _notify_answer(recipient: InquiryRecipient, context: dict) -> None:
    url = f"{settings.SITE_URL}{reverse('inquiries:sent', args=[recipient.inquiry_id])}"
    for user in _institution_users(recipient.inquiry):
        key = f"offer_received:{recipient.pk}"
        if recipient.inquiry.author_id is None:
            key += f":{user.pk}"
        notify(
            Kind.OFFER_RECEIVED,
            key,
            user,
            {"cta_url": url, "artist_name": recipient.artist.name, **context},
        )


def send_offer(user, inquiry_id: int, values: dict[str, Any]) -> InquiryRecipient | None:
    """The artist sends an offer for a recipient row that is still `new` (US-5.4, D21).

    One transaction under a row lock: status -> `offer_sent`, the offer is stored, one e-mail
    (catalog row 7) and one `offer_sent` event. Returns None when the row is not the user's
    (404). Raises `AnswerRefused` when it is already answered (nothing changes, so a repeated
    POST sends no second e-mail) and `AnswerInvalid` for a broken rule (nothing saved)."""
    with transaction.atomic():
        recipient = _answerable(user, inquiry_id)
        if recipient is None:
            return None
        if recipient.status != RecipientStatus.NEW:
            raise _already_answered()
        errors = offer_errors(values)
        if errors:
            raise AnswerInvalid(errors)
        now = timezone.now()
        offer = RecipientOffer.objects.create(
            recipient=recipient,
            price_pln=values["price_pln"],
            billing_form=values["billing_form"],
            includes=values["includes"].strip(),
            conditions=(values.get("conditions") or "").strip(),
            proposed_date=values.get("proposed_date"),
            valid_until=values["valid_until"],
            created_at=now,
        )
        recipient.status = RecipientStatus.OFFER_SENT
        recipient.save(update_fields=["status"])
        _notify_answer(
            recipient,
            {
                "outcome": "offer",
                "price": f"{offer.price_pln:.2f}".replace(".", ","),
                "billing_form": offer.get_billing_form_display(),
            },
        )
        analytics.track(
            "offer_sent",
            actor=user,
            obj=recipient.inquiry,
            inquiry_id=recipient.inquiry_id,
            response_hours=_response_hours(recipient.inquiry, now),
        )
    return recipient


def decline(user, inquiry_id: int, values: dict[str, Any]) -> InquiryRecipient | None:
    """The artist declines with a reason (US-5.4): same guarantees as `send_offer`."""
    with transaction.atomic():
        recipient = _answerable(user, inquiry_id)
        if recipient is None:
            return None
        if recipient.status != RecipientStatus.NEW:
            raise _already_answered()
        errors = decline_errors(values)
        if errors:
            raise AnswerInvalid(errors)
        answer = RecipientDecline.objects.create(
            recipient=recipient,
            reason=values["reason"],
            comment=(values.get("comment") or "").strip(),
        )
        recipient.status = RecipientStatus.DECLINED
        recipient.save(update_fields=["status"])
        _notify_answer(recipient, {"outcome": "decline", "reason": answer.get_reason_display()})
        analytics.track(
            "inquiry_declined",
            actor=user,
            obj=recipient.inquiry,
            inquiry_id=recipient.inquiry_id,
            reason=answer.reason,
        )
    return recipient


def answers_of(inquiry: Inquiry) -> list[InquiryRecipient]:
    """Each recipient with its artist and answer (`offer_answer` / `decline_answer`, or None):
    for the institution's page. Call only for an inquiry `sent_for()` returned."""
    rows = inquiry.recipients.select_related("artist", "offer_answer", "decline_answer").annotate(
        message_count=Count("messages")
    )
    return list(rows.order_by("pk"))


# --- the institution's decision (US-5.5, D20) -----------------------------------------------------


class DecisionRefused(Exception):
    """The institution cannot accept or reject (already decided, expired, not answered).
    `message` is Polish and safe to show. Nothing was changed."""

    def __init__(self, message):
        super().__init__(str(message))
        self.message = message


def offers_of(inquiry: Inquiry) -> list[InquiryRecipient]:
    """Recipients that sent an offer, cheapest first (for the side-by-side comparison)."""
    rows = [r for r in answers_of(inquiry) if hasattr(r, "offer_answer")]
    return sorted(rows, key=lambda r: (r.offer_answer.price_pln, r.pk))


def _decision_lock(user, inquiry_id: int, recipient_id: int):
    """(inquiry, recipient) of the user's own institution, both rows locked, or None (404)."""
    member = institution_services.member_for(user)
    if member is None or not user.is_confirmed:
        return None
    inquiry = (
        Inquiry.objects.select_for_update()
        .filter(pk=inquiry_id, institution_id=member.institution_id)
        .exclude(status=InquiryStatus.DRAFT)
        .first()
    )
    if inquiry is None:
        return None
    recipient = (
        InquiryRecipient.objects.select_for_update(of=("self",))
        .select_related("artist__user", "offer_answer")
        .filter(pk=recipient_id, inquiry=inquiry)
        .first()
    )
    if recipient is None:
        return None
    return inquiry, recipient


def _check_decidable(inquiry: Inquiry, recipient: InquiryRecipient) -> None:
    if inquiry.status == InquiryStatus.ACCEPTED:
        raise DecisionRefused(_("To zapytanie ma już zaakceptowaną ofertę. Nic nie zmieniono."))
    if recipient.status != RecipientStatus.OFFER_SENT or not hasattr(recipient, "offer_answer"):
        raise DecisionRefused(_("Ta oferta nie czeka już na decyzję. Nic nie zmieniono."))


def _date_text(inquiry: Inquiry, offer: RecipientOffer) -> str:
    if offer.proposed_date:
        return offer.proposed_date.strftime("%d.%m.%Y")
    if inquiry.date_kind == DateKind.FLEXIBLE or inquiry.date_from is None:
        return str(_("termin elastyczny"))
    text = inquiry.date_from.strftime("%d.%m.%Y")
    if inquiry.date_to:
        text += f" – {inquiry.date_to.strftime('%d.%m.%Y')}"
    return text


def _institution_contact_email(inquiry: Inquiry) -> str:
    """The institution contact shown to the accepted artist (D9): the author's e-mail, or the
    first member's when the author account is gone. The institution has no e-mail of its own."""
    users = _institution_users(inquiry)
    return users[0].email if users else ""


def institution_contact(inquiry: Inquiry) -> dict[str, str]:
    """What the accepted artist may see of the institution. Call only for the accepted
    recipient of an accepted inquiry (D9, D20)."""
    institution = inquiry.institution
    return {
        "name": institution.name,
        "locality": institution.locality,
        "place": inquiry.place,
        "email": _institution_contact_email(inquiry),
    }


def accept_offer(user, inquiry_id: int, recipient_id: int) -> InquiryRecipient | None:
    """Accept one offer as a preliminary reservation (US-5.5, D20).

    One transaction under a lock on the inquiry row, so two members cannot accept two offers:
    the chosen recipient becomes `accepted`, every other `new` / `offer_sent` recipient
    `rejected` (`declined` stays), the inquiry `accepted`. E-mails: `offer_accepted` to the
    artist and to the author (each with the other side's contact), `other_artist_chosen` to each
    artist moved to `rejected`. Returns None for a foreign or unknown row (404); raises
    `DecisionRefused` otherwise (nothing changed, nothing queued)."""
    with transaction.atomic():
        locked = _decision_lock(user, inquiry_id, recipient_id)
        if locked is None:
            return None
        inquiry, chosen = locked
        _check_decidable(inquiry, chosen)
        offer = chosen.offer_answer
        if offer.valid_until < today():
            raise DecisionRefused(_("Ta oferta wygasła. Nie można jej już zaakceptować."))
        others = list(
            inquiry.recipients.select_for_update(of=("self",))
            .select_related("artist__user")
            .filter(status__in=[RecipientStatus.NEW, RecipientStatus.OFFER_SENT])
            .exclude(pk=chosen.pk)
            .order_by("pk")
        )
        chosen.status = RecipientStatus.ACCEPTED
        chosen.save(update_fields=["status"])
        InquiryRecipient.objects.filter(pk__in=[r.pk for r in others]).update(
            status=RecipientStatus.REJECTED
        )
        now = timezone.now()
        inquiry.status = InquiryStatus.ACCEPTED
        inquiry.updated_at = now
        inquiry.save(update_fields=["status", "updated_at"])
        inquiry = Inquiry.objects.select_related("institution").get(pk=inquiry.pk)
        _notify_accepted(inquiry, chosen, offer)
        for other in others:
            notify(
                Kind.OTHER_ARTIST_CHOSEN,
                f"other_artist_chosen:{other.pk}",
                other.artist.user,
                {"cta_url": _received_url(inquiry)},
            )
        analytics.track(
            "offer_accepted",
            actor=user,
            obj=inquiry,
            inquiry_id=inquiry.pk,
            response_hours=round(max((now - offer.created_at).total_seconds(), 0) / 3600, 1),
        )
    return chosen


def performance_date(recipient: InquiryRecipient) -> date | None:
    """The day of the performance (US-5.7): the proposed date of the recipient's offer when set,
    otherwise the inquiry's last date (`date_to` for a range, `date_from` for a specific date).
    None for a flexible inquiry without a proposed date: nobody is asked then (D-log US-5.7)."""
    offer = getattr(recipient, "offer_answer", None)
    if offer is not None and offer.proposed_date is not None:
        return offer.proposed_date
    inquiry = recipient.inquiry
    if inquiry.date_kind == DateKind.FLEXIBLE:
        return None
    return inquiry.date_to or inquiry.date_from


def _received_url(inquiry: Inquiry) -> str:
    return f"{settings.SITE_URL}{reverse('inquiries:received', args=[inquiry.pk])}"


def _notify_accepted(inquiry: Inquiry, chosen: InquiryRecipient, offer: RecipientOffer) -> None:
    summary = {
        "date": _date_text(inquiry, offer),
        "place": inquiry.place,
        "children_count": inquiry.children_count,
        "price": f"{offer.price_pln:.2f}".replace(".", ","),
        "billing_form": offer.get_billing_form_display(),
        "includes": offer.includes,
    }
    contact = institution_contact(inquiry)
    notify(
        Kind.OFFER_ACCEPTED,
        f"offer_accepted:{chosen.pk}:artist",
        chosen.artist.user,
        {
            **summary,
            "cta_url": _received_url(inquiry),
            "side": "artist",
            "contact_name": f"{contact['name']}, {contact['locality']}",
            "contact_email": contact["email"],
        },
    )
    url = f"{settings.SITE_URL}{reverse('inquiries:sent', args=[inquiry.pk])}"
    for user in _institution_users(inquiry):
        key = f"offer_accepted:{chosen.pk}:institution"
        if inquiry.author_id is None:
            key += f":{user.pk}"
        notify(
            Kind.OFFER_ACCEPTED,
            key,
            user,
            {
                **summary,
                "cta_url": url,
                "side": "institution",
                "contact_name": chosen.artist.name,
                "contact_email": chosen.artist.user.email,
            },
        )


def reject_offer(user, inquiry_id: int, recipient_id: int) -> InquiryRecipient | None:
    """Reject one offer (US-5.5): that recipient becomes `rejected`, nothing else changes and no
    e-mail is sent (the catalog has no row for it). Same return and errors as `accept_offer`."""
    with transaction.atomic():
        locked = _decision_lock(user, inquiry_id, recipient_id)
        if locked is None:
            return None
        inquiry, recipient = locked
        _check_decidable(inquiry, recipient)
        recipient.status = RecipientStatus.REJECTED
        recipient.save(update_fields=["status"])
        analytics.track("offer_rejected", actor=user, obj=inquiry, inquiry_id=inquiry.pk)
    return recipient


def accepted_contact(user, inquiry_id: int) -> dict[str, str] | None:
    """The institution contact for the artist's own accepted row (D9), else None: another artist,
    a rejected or not yet accepted row never gets it."""
    row = _received_row(user, inquiry_id)
    if row is None or not row.is_chosen:
        return None
    return institution_contact(row.inquiry)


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
        "read": True,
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
        # US-5.4 demo: one recipient answers with an offer, the next declines, the last stays new.
        "answers": ("offer", "decline"),
    },
    {
        # US-5.7 demo: an accepted inquiry whose performance date has passed, so the
        # "Czy występ się odbył?" page can be shown.
        "member": 1,
        "artists": (1,),
        "status": InquiryStatus.ACCEPTED,
        "date_kind": DateKind.SPECIFIC,
        "days_ahead": -2,
        "children_count": 32,
        "age_group": "grades_4_6",
        "classes": "klasy 5",
        "approx_hour": time(9, 0),
        "budget_pln": 900,
        "notes": "Występ w sali gimnastycznej; prosimy o przybycie pół godziny wcześniej.",
        "sent_days_ago": 20,
        "accepted": True,
    },
)

#: The seeded offer's short Polish sentences, without names of people.
SEED_OFFER_PRICE = Decimal("1500.00")
SEED_OFFER_INCLUDES = "Warsztat dla klasy oraz krótka rozmowa z uczniami."
SEED_OFFER_CONDITIONS = "Dojazd po stronie artysty; sala z projektorem i tablicą."

#: The accepted offer of the US-5.7 demo (a performance two days ago).
SEED_ACCEPTED_PRICE = Decimal("900.00")
SEED_ACCEPTED_INCLUDES = "Występ dla uczniów oraz krótkie spotkanie po nim."
SEED_ACCEPTED_CONDITIONS = "Dojazd po stronie artysty; scenę i nagłośnienie zapewnia szkoła."


def _seed_accepted_offer(inquiry: Inquiry, recipients: list[InquiryRecipient]) -> None:
    """Write the accepted demo offer straight to the tables (US-5.7): a second run finds the
    offer and changes nothing. Deliberately not `send_offer` / `accept_offer`: seeding queues
    no e-mail and records no analytics event. No performance answer is written."""
    if not recipients:
        return
    recipient = recipients[0]
    _, created = RecipientOffer.objects.get_or_create(
        recipient=recipient,
        defaults={
            "price_pln": SEED_ACCEPTED_PRICE,
            "billing_form": BillingForm.BILL,
            "includes": SEED_ACCEPTED_INCLUDES,
            "conditions": SEED_ACCEPTED_CONDITIONS,
            "proposed_date": today() - timedelta(days=2),
            "valid_until": today() - timedelta(days=6),
            "created_at": timezone.now(),
        },
    )
    if created or recipient.status != RecipientStatus.ACCEPTED:
        recipient.status = RecipientStatus.ACCEPTED
        recipient.save(update_fields=["status"])
    if inquiry.status != InquiryStatus.ACCEPTED:
        inquiry.status = InquiryStatus.ACCEPTED
        inquiry.save(update_fields=["status"])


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


def _seed_answers(inquiry: Inquiry, recipients: list[InquiryRecipient], answers) -> None:
    """Write the demo answers (`offer`, `decline`) straight to the tables, one per recipient in
    order (US-5.4). Deliberately not `send_offer` / `decline`: seeding queues no e-mail and
    records no analytics event. `get_or_create` keeps a second run a no-op, and a recipient
    without an entry stays `new` and unread."""
    now = timezone.now()
    proposed = inquiry.date_from or today() + timedelta(days=30)
    valid_until = today() + timedelta(days=OFFER_VALID_DAYS)
    for recipient, answer in zip(recipients, answers, strict=False):
        if answer == "offer":
            _, created = RecipientOffer.objects.get_or_create(
                recipient=recipient,
                defaults={
                    "price_pln": SEED_OFFER_PRICE,
                    "billing_form": BillingForm.VAT_INVOICE,
                    "includes": SEED_OFFER_INCLUDES,
                    "conditions": SEED_OFFER_CONDITIONS,
                    "proposed_date": proposed,
                    "valid_until": valid_until,
                    "created_at": now,
                },
            )
            status = RecipientStatus.OFFER_SENT
        elif answer == "decline":
            _, created = RecipientDecline.objects.get_or_create(
                recipient=recipient,
                defaults={
                    "reason": DeclineReason.OUT_OF_AREA,
                    "comment": "",
                    "created_at": now,
                },
            )
            status = RecipientStatus.DECLINED
        else:
            continue
        if created or recipient.status == RecipientStatus.NEW:
            recipient.status = status
            recipient.save(update_fields=["status"])


def seed_inquiries() -> int:
    """Four synthetic inquiries from seeded institution members to seeded published artists
    (idempotent; run after `seed_users`, `seed_artists` and `seed_members`). Returns how many
    were created. One recipient of the three-artist inquiry has a demo offer, the next a decline
    and the last stays unread `new` (US-5.4); the single-artist one is marked read. The fourth
    inquiry is `accepted` with one accepted recipient and an offer for a performance two days
    ago, for the "Czy występ się odbył?" page (US-5.7). It writes the rows directly: no send
    service and no notification is called, so the seed queues no e-mail and records no analytics
    event. An already seeded inquiry (an older database) gets the answers and read marks added,
    so `make seed` still shows the demo."""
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
        inquiry = Inquiry.objects.filter(author=member.user, notes=spec["notes"]).first()
        if inquiry is None:
            date_from = start + timedelta(days=spec["days_ahead"])
            date_to = (
                date_from + timedelta(days=spec["range_days"]) if spec.get("range_days") else None
            )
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
                sent_at=(
                    None
                    if spec["status"] == InquiryStatus.DRAFT
                    else now - timedelta(days=spec.get("sent_days_ago", 0))
                ),
            )
            recipients = InquiryRecipient.objects.bulk_create(
                [InquiryRecipient(inquiry=inquiry, artist=artist) for artist in artists]
            )
            created += 1
        else:
            recipients = list(inquiry.recipients.order_by("pk"))
        if spec.get("read"):
            InquiryRecipient.objects.filter(
                pk__in=[recipient.pk for recipient in recipients], read_at__isnull=True
            ).update(read_at=now)
        if spec.get("accepted"):
            _seed_accepted_offer(inquiry, recipients)
        _seed_answers(inquiry, recipients, spec.get("answers", ()))
    return created
