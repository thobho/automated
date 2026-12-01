"""Reminder, expiry and the "Czy występ się odbył?" question (US-5.7, D22, D134, D141).

Three periodic jobs (see `tasks.py`) call `send_reminders`, `expire_overdue` and
`ask_performance_questions`. Each handles one recipient per transaction, under a row lock with a
status re-check, so an artist answering or an institution accepting at the same moment wins or
loses cleanly. E-mails go through `notify` with one event key per recipient (and side), so a
second run queues nothing. The answer to the performance question is `answer_performance`: only
the institution's answer sets the final status (D22).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.analytics import services as analytics
from apps.institutions import services as institution_services
from apps.notifications.models import Kind
from apps.notifications.services import notify

from . import services
from .models import (
    CHOSEN_STATUSES,
    InquiryRecipient,
    InquiryStatus,
    PerformanceAnswer,
    RecipientStatus,
    Side,
)

if TYPE_CHECKING:
    from .models import Inquiry

REMINDER_AFTER = timedelta(hours=48)
EXPIRE_AFTER = timedelta(days=14)


def _url(name: str, inquiry_id: int) -> str:
    return f"{settings.SITE_URL}{reverse(name, args=[inquiry_id])}"


def _notify_institution(kind, key: str, inquiry: Inquiry, context: dict) -> None:
    """To the author, or to every member when the author account is gone (as in US-5.4)."""
    for user in services._institution_users(inquiry):
        user_key = f"{key}:{user.pk}" if inquiry.author_id is None else key
        notify(kind, user_key, user, context)


def _locked(recipient_id: int) -> InquiryRecipient | None:
    return (
        InquiryRecipient.objects.select_for_update(of=("self",))
        .select_related("inquiry__institution", "artist__user", "offer_answer")
        .filter(pk=recipient_id)
        .first()
    )


# --- reminder after 48 h (catalog row 6) ---------------------------------------


def send_reminders(*, now=None) -> int:
    """One reminder to every artist whose recipient is still `new` 48 hours after sending (and not
    yet due to expire). Returns how many e-mails were queued now."""
    now = now or timezone.now()
    ids = list(
        InquiryRecipient.objects.filter(
            status=RecipientStatus.NEW,
            inquiry__status=InquiryStatus.NEW,
            inquiry__sent_at__lte=now - REMINDER_AFTER,
            inquiry__sent_at__gt=now - EXPIRE_AFTER,
        ).values_list("pk", flat=True)
    )
    queued = 0
    for recipient_id in ids:
        with transaction.atomic():
            row = _locked(recipient_id)
            if row is None or row.status != RecipientStatus.NEW:
                continue
            sent = notify(
                Kind.INQUIRY_REMINDER,
                f"inquiry_reminder:{row.pk}",
                row.artist.user,
                {"cta_url": _url("inquiries:received", row.inquiry_id)},
            )
            queued += sent is not None
    return queued


# --- expiry (catalog row 10) ---------------------------------------------------


def expire_overdue(*, now=None) -> int:
    """`new` recipients 14 days after sending, and `offer_sent` recipients whose offer is valid
    until a day before today (Europe/Warsaw), become `expired`; the artist and the author are told
    once. Returns how many recipients were expired now."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    due = InquiryRecipient.objects.filter(
        Q(status=RecipientStatus.NEW, inquiry__sent_at__lte=now - EXPIRE_AFTER)
        | Q(status=RecipientStatus.OFFER_SENT, offer_answer__valid_until__lt=today)
    )
    expired = 0
    for recipient_id in list(due.values_list("pk", flat=True)):
        with transaction.atomic():
            row = _locked(recipient_id)
            if row is None:
                continue
            if row.status == RecipientStatus.NEW:
                if row.inquiry.sent_at is None or row.inquiry.sent_at > now - EXPIRE_AFTER:
                    continue
                what = "inquiry"
            elif row.status == RecipientStatus.OFFER_SENT:
                offer = getattr(row, "offer_answer", None)
                if offer is None or offer.valid_until >= today:
                    continue
                what = "offer"
            else:
                continue
            row.status = RecipientStatus.EXPIRED
            row.save(update_fields=["status"])
            context = {"what": what}
            notify(
                Kind.INQUIRY_EXPIRED,
                f"inquiry_expired:{row.pk}:artist",
                row.artist.user,
                {**context, "cta_url": _url("inquiries:received", row.inquiry_id)},
            )
            _notify_institution(
                Kind.INQUIRY_EXPIRED,
                f"inquiry_expired:{row.pk}:institution",
                row.inquiry,
                {**context, "cta_url": _url("inquiries:sent", row.inquiry_id)},
            )
            analytics.track(
                "inquiry_expired", obj=row.inquiry, inquiry_id=row.inquiry_id, what=what
            )
            expired += 1
    return expired


# --- the performance question (catalog row 12) ---------------------------------


def ask_performance_questions(*, now=None) -> int:
    """Both sides of every `accepted` recipient whose performance date is yesterday or earlier get
    the question once. A flexible inquiry without a proposed date has no date, so no question.
    Returns how many recipients were asked now."""
    today = timezone.localdate(now)
    last_day = Coalesce("offer_answer__proposed_date", "inquiry__date_to", "inquiry__date_from")
    candidates = (
        InquiryRecipient.objects.filter(
            status=RecipientStatus.ACCEPTED, performance_asked_at__isnull=True
        )
        .annotate(last_day=last_day)
        .filter(last_day__lt=today)
        .values_list("pk", flat=True)
    )
    asked = 0
    for recipient_id in list(candidates):
        with transaction.atomic():
            row = _locked(recipient_id)
            if row is None or row.status != RecipientStatus.ACCEPTED:
                continue
            if row.performance_asked_at is not None:
                continue
            date = services.performance_date(row)
            if date is None or date >= today:
                continue
            row.performance_asked_at = now or timezone.now()
            row.save(update_fields=["performance_asked_at"])
            url = _url("inquiries:performance", row.inquiry_id)
            notify(
                Kind.PERFORMANCE_CHECK,
                f"performance_check:{row.pk}:artist",
                row.artist.user,
                {"cta_url": url},
            )
            _notify_institution(
                Kind.PERFORMANCE_CHECK,
                f"performance_check:{row.pk}:institution",
                row.inquiry,
                {"cta_url": url},
            )
            asked += 1
    return asked


# --- the answer (US-5.7, D22) --------------------------------------------------


class PerformanceRefused(Exception):
    """The answer cannot be stored (already answered, not open any more). `message` is Polish."""

    def __init__(self, message):
        super().__init__(str(message))
        self.message = message


@dataclass
class PerformanceCase:
    """What one viewer sees on the performance page."""

    recipient: InquiryRecipient
    side: str
    answers: dict  # side -> PerformanceAnswer
    can_answer: bool

    @property
    def mine(self):
        return self.answers.get(self.side)

    @property
    def other(self):
        return self.answers.get(Side.INSTITUTION if self.side == Side.ARTIST else Side.ARTIST)


def _find_row(user, inquiry_id: int, *, lock: bool) -> tuple[InquiryRecipient, str] | None:
    """The chosen recipient row of the inquiry and the viewer's side, or None (404): the artist
    behind the row, or a confirmed member of the inquiry's institution. Nobody else."""
    rows = InquiryRecipient.objects.select_related("inquiry__institution", "artist__user")
    if lock:
        rows = rows.select_for_update(of=("self",))
    rows = rows.select_related("offer_answer").filter(
        inquiry_id=inquiry_id, status__in=CHOSEN_STATUSES
    )
    own = rows.filter(artist__user=user).first()
    if own is not None:
        return own, Side.ARTIST
    member = institution_services.member_for(user)
    if member is None or not user.is_confirmed:
        return None
    row = rows.filter(inquiry__institution_id=member.institution_id).first()
    return (row, Side.INSTITUTION) if row is not None else None


def _passed(row: InquiryRecipient) -> bool:
    date = services.performance_date(row)
    return date is not None and date < services.today()


def performance_due(user, inquiry_id: int) -> bool:
    """Whether the viewer has a performance question to look at for this inquiry (used by the
    inquiry pages to show the link)."""
    return performance_case(user, inquiry_id) is not None


def performance_case(user, inquiry_id: int) -> PerformanceCase | None:
    """The performance page's data for the viewer, or None (404): only the two sides, only for
    the accepted offer, only once its performance date has passed."""
    found = _find_row(user, inquiry_id, lock=False)
    if found is None:
        return None
    row, side = found
    if not _passed(row):
        return None
    answers = {a.side: a for a in row.performance_answers.all()}
    return PerformanceCase(
        recipient=row,
        side=side,
        answers=answers,
        can_answer=side not in answers
        and (side == Side.ARTIST or row.status == RecipientStatus.ACCEPTED),
    )


def answer_performance(user, inquiry_id: int, performed: bool) -> PerformanceCase | None:
    """Store the viewer's answer. One transaction under a row lock. The institution's answer sets
    `performed` / `not_performed` (and records `performance_confirmed` for yes); the artist's is
    only stored (D22). Returns None for 404, raises `PerformanceRefused` for a second answer."""
    with transaction.atomic():
        found = _find_row(user, inquiry_id, lock=True)
        if found is None:
            return None
        row, side = found
        if not _passed(row):
            return None
        if row.performance_answers.filter(side=side).exists():
            raise PerformanceRefused(
                _("Już odpowiedziałeś na to pytanie. Odpowiedzi nie można zmienić.")
            )
        if side == Side.INSTITUTION and row.status != RecipientStatus.ACCEPTED:
            raise PerformanceRefused(_("Ten występ został już rozliczony."))
        PerformanceAnswer.objects.create(
            recipient=row, side=side, performed=performed, answered_by=user
        )
        if side == Side.INSTITUTION:
            row.status = RecipientStatus.PERFORMED if performed else RecipientStatus.NOT_PERFORMED
            row.save(update_fields=["status"])
            if performed:
                analytics.track(
                    "performance_confirmed",
                    actor=user,
                    obj=row.inquiry,
                    inquiry_id=row.inquiry_id,
                )
    return performance_case(user, inquiry_id)
