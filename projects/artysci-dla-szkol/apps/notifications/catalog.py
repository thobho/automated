"""Notification catalog (US-7.1, D28): every notification the service sends is declared here once.

Each entry says who gets it (`Recipient`), through which channels (only e-mail and in-service,
D28), whether the person can switch it off (`OptOut`, stored only: preferences are US-7.3) and
which e-mail template renders it. Code sends through `notify` (see `services.notify`), never
through `queue_email` directly.

The 17 numbered entries are the rows of the table in docs/STORIES.md US-7.1. Three more kinds are
system messages without a row in that table (change of the e-mail address, insurance reminder);
they have `number = None`.

The catalog is validated when this module is imported: a channel other than `email` / `in_app`,
a kind that is not in `Kind` or a missing `Kind` raises `CatalogError`.
"""

from dataclasses import dataclass
from enum import StrEnum

from django.utils.translation import gettext_lazy as _

from .models import Kind

EMAIL = "email"
IN_APP = "in_app"
CHANNELS = frozenset({EMAIL, IN_APP})  # D28: no SMS, no push


class CatalogError(ValueError):
    """The catalog declares something that is not allowed."""


class Recipient(StrEnum):
    ANY = "any"  # every user (type 1)
    INSTITUTION = "institution"
    ARTIST = "artist"
    BOTH = "both"  # both parties of an inquiry
    OTHER_PARTY = "other_party"  # the party that did not cause the event
    CONTENT_AUTHOR = "content_author"


class OptOut(StrEnum):
    NEVER = "never"  # needed for inquiries to work
    YES = "yes"
    YES_IMMEDIATE_DAILY_OFF = "yes: immediately / daily / off"
    YES_IMMEDIATE_DAILY = "yes: immediately / daily"


@dataclass(frozen=True)
class Entry:
    kind: str
    number: int | None  # row in the US-7.1 table; None for system messages
    recipient: Recipient
    opt_out: OptOut
    template: str  # prefix of `<prefix>.html` and `<prefix>.txt`
    subject: object  # default subject (Polish, lazy); a caller may pass its own
    cta_label: object  # default label of the one main button
    channels: tuple[str, ...] = (EMAIL, IN_APP)
    grouped: bool = False  # D27: thread e-mails are grouped (applied in US-5.6)
    triggered: bool = False  # True when code sends it today (the rest only have a template)


def _t(name: str) -> str:
    return f"notifications/email/{name}"


_ENTRIES = (
    Entry(
        Kind.LOGIN_CODE, 1, Recipient.ANY, OptOut.NEVER, "accounts/email/login",
        _("Logowanie do serwisu Artyści dla szkół"), _("Zaloguj się"), channels=(EMAIL,),
        triggered=True,
    ),
    Entry(
        Kind.INSTITUTION_VERIFIED, 2, Recipient.INSTITUTION, OptOut.NEVER,
        _t("institution_verified"), _("Placówka zweryfikowana"), _("Przejdź do panelu placówki"),
        triggered=True,
    ),
    Entry(
        Kind.PROFILE_STATUS, 3, Recipient.ARTIST, OptOut.NEVER, _t("profile_status"),
        _("Profil wygenerowany lub wymaga uwagi"), _("Zobacz profil"), triggered=True,
    ),
    Entry(
        Kind.PROFILE_PUBLISHED, 4, Recipient.ARTIST, OptOut.NEVER, _t("profile_published"),
        _("Profil opublikowany lub wycofany"), _("Przejdź do publikacji"), triggered=True,
    ),
    Entry(
        Kind.NEW_INQUIRY, 5, Recipient.ARTIST, OptOut.NEVER, _t("new_inquiry"),
        _("Nowe zapytanie"), _("Zobacz zapytanie"), triggered=True,
    ),
    Entry(
        Kind.INQUIRY_REMINDER, 6, Recipient.ARTIST, OptOut.NEVER, _t("inquiry_reminder"),
        _("Zapytanie czeka na odpowiedź"), _("Odpowiedz na zapytanie"), triggered=True,
    ),
    Entry(
        Kind.OFFER_RECEIVED, 7, Recipient.INSTITUTION, OptOut.NEVER, _t("offer_received"),
        _("Otrzymano ofertę lub odmowę"), _("Zobacz odpowiedź"), triggered=True,
    ),
    Entry(
        Kind.OFFER_ACCEPTED, 8, Recipient.BOTH, OptOut.NEVER, _t("offer_accepted"),
        _("Oferta zaakceptowana"), _("Zobacz kontakty"), triggered=True,
    ),
    Entry(
        Kind.OTHER_ARTIST_CHOSEN, 9, Recipient.ARTIST, OptOut.NEVER, _t("other_artist_chosen"),
        _("Placówka wybrała innego artystę"), _("Zobacz zapytanie"), triggered=True,
    ),
    Entry(
        Kind.INQUIRY_EXPIRED, 10, Recipient.BOTH, OptOut.NEVER, _t("inquiry_expired"),
        _("Zapytanie lub oferta wygasła"), _("Zobacz szczegóły"), triggered=True,
    ),
    Entry(
        Kind.CANCELLED, 11, Recipient.OTHER_PARTY, OptOut.NEVER, _t("cancelled"),
        _("Zapytanie zostało anulowane"), _("Zobacz szczegóły"),
    ),
    Entry(
        Kind.PERFORMANCE_CHECK, 12, Recipient.BOTH, OptOut.NEVER, _t("performance_check"),
        _("Czy występ się odbył?"), _("Potwierdź odpowiedź"), triggered=True,
    ),
    Entry(
        Kind.THREAD_MESSAGE, 13, Recipient.OTHER_PARTY, OptOut.YES, _t("thread_message"),
        _("Nowa wiadomość w wątku"), _("Przejdź do wątku"), grouped=True,
        triggered=True,
    ),
    Entry(
        Kind.NOTICE_MATCH, 14, Recipient.ARTIST, OptOut.YES_IMMEDIATE_DAILY_OFF,
        _t("notice_match"), _("Nowe pasujące ogłoszenie"), _("Zobacz ogłoszenie"),
    ),
    Entry(
        Kind.NOTICE_OFFER, 15, Recipient.INSTITUTION, OptOut.YES_IMMEDIATE_DAILY,
        _t("notice_offer"), _("Nowa oferta do ogłoszenia"), _("Zobacz ofertę"),
    ),
    Entry(
        Kind.NOTICE_NO_OFFERS, 16, Recipient.INSTITUTION, OptOut.NEVER, _t("notice_no_offers"),
        _("Termin ogłoszenia mija bez ofert"), _("Zobacz ogłoszenie"),
    ),
    Entry(
        Kind.MODERATION_DECISION, 17, Recipient.CONTENT_AUTHOR, OptOut.NEVER,
        _t("moderation_decision"), _("Decyzja moderacji"), _("Zobacz decyzję"),
    ),
    # System messages without a row in the US-7.1 table.
    Entry(
        Kind.EMAIL_CHANGE, None, Recipient.ANY, OptOut.NEVER, "accounts/email/email_change",
        _("Potwierdź nowy adres e-mail"), _("Potwierdź adres e-mail"), channels=(EMAIL,),
        triggered=True,
    ),
    Entry(
        Kind.EMAIL_CHANGE_NOTICE, None, Recipient.ANY, OptOut.NEVER,
        "accounts/email/email_change_notice", _("Prośba o zmianę adresu e-mail"),
        _("Przejdź do ustawień konta"), channels=(EMAIL,), triggered=True,
    ),
    Entry(
        Kind.INSURANCE_EXPIRED, None, Recipient.ARTIST, OptOut.NEVER,
        "trust/email/insurance_expired", _("Twoje oświadczenie o ubezpieczeniu OC wygasło"),
        _("Przejdź do kreatora profilu"), channels=(EMAIL,), triggered=True,
    ),
)  # fmt: skip


def build_catalog(entries=_ENTRIES) -> dict[str, Entry]:
    """Validate the entries and index them by kind. Raises `CatalogError`."""
    catalog: dict[str, Entry] = {}
    for entry in entries:
        if entry.kind not in Kind.values:
            raise CatalogError(f"{entry.kind!r} is not a notification kind")
        if entry.kind in catalog:
            raise CatalogError(f"{entry.kind!r} is declared twice")
        if not entry.channels:
            raise CatalogError(f"{entry.kind}: at least one channel is needed")
        bad = set(entry.channels) - CHANNELS
        if bad:
            raise CatalogError(f"{entry.kind}: channel {sorted(bad)} is not allowed (D28)")
        catalog[entry.kind] = entry
    missing = set(Kind.values) - set(catalog)
    if missing:
        raise CatalogError(f"kinds without a catalog entry: {sorted(missing)}")
    return catalog


CATALOG = build_catalog()


def get(kind: str) -> Entry:
    """The entry of a kind; `KeyError` when it is not in the catalog."""
    return CATALOG[str(kind)]
