from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.artists.models import Artist, Audience, Offer
from apps.institutions.models import Institution

MAX_CHILDREN = 1000


class InquiryStatus(models.TextChoices):
    """Lifecycle of an inquiry (E5). `draft` until sent (US-5.2), then `new`; later statuses come
    with US-5.3+. The field is a plain CharField, so they need no migration of existing rows."""

    DRAFT = "draft", _("szkic")
    NEW = "new", _("nowe")
    ACCEPTED = "accepted", _("zaakceptowane")


class DateKind(models.TextChoices):
    SPECIFIC = "specific", _("konkretna data")
    RANGE = "range", _("przedział dat")
    FLEXIBLE = "flexible", _("elastycznie")


class Inquiry(models.Model):
    """A request from an institution to one or more artists (D19: up to 3, US-5.2).

    Written only by `services.save_draft()`. Contains no artist contact data (D9)."""

    institution = models.ForeignKey(
        Institution, on_delete=models.PROTECT, related_name="inquiries", verbose_name=_("placówka")
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="+",
        verbose_name=_("autor"),
    )
    status = models.CharField(
        max_length=16, choices=InquiryStatus.choices, default=InquiryStatus.DRAFT
    )
    date_kind = models.CharField(_("termin"), max_length=16, choices=DateKind.choices)
    date_from = models.DateField(_("data lub początek przedziału"), null=True, blank=True)
    date_to = models.DateField(_("koniec przedziału"), null=True, blank=True)
    approx_hour = models.TimeField(_("przybliżona godzina"), null=True, blank=True)
    place = models.CharField(_("miejsce"), max_length=300)
    children_count = models.PositiveIntegerField(_("liczba dzieci"))
    age_group = models.CharField(
        _("grupa wiekowa"), max_length=32, choices=Audience.choices, blank=True
    )
    classes = models.CharField(_("klasy"), max_length=200, blank=True)
    offer = models.ForeignKey(
        Offer, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    budget_pln = models.PositiveIntegerField(_("budżet (zł)"), null=True, blank=True)
    notes = models.TextField(_("uwagi o sali i warunkach"), max_length=2000, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(_("wysłano"), null=True, blank=True)

    class Meta:
        verbose_name = _("zapytanie")
        verbose_name_plural = _("zapytania")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(children_count__gte=1, children_count__lte=MAX_CHILDREN),
                name="inquiry_children_1_to_1000",
            ),
            models.CheckConstraint(
                condition=models.Q(date_to__isnull=True)
                | models.Q(date_from__isnull=True)
                | models.Q(date_to__gte=models.F("date_from")),
                name="inquiry_range_end_not_before_start",
            ),
        ]
        indexes = [models.Index(fields=("institution", "status"), name="inquiry_inst_status")]

    def __str__(self) -> str:
        return f"Inquiry {self.pk}"


class RecipientStatus(models.TextChoices):
    """One artist's own status of an inquiry (E5 lifecycle, D138). Each of up to 3 artists answers
    separately. Only `new` is set so far; later stories (US-5.4 ...) set the rest."""

    NEW = "new", _("nowe")
    OFFER_SENT = "offer_sent", _("oferta wysłana")
    DECLINED = "declined", _("odrzucone przez artystę")
    ACCEPTED = "accepted", _("zaakceptowane")
    REJECTED = "rejected", _("odrzucone przez placówkę")
    EXPIRED = "expired", _("wygasłe")
    CANCELLED = "cancelled", _("anulowane")
    PERFORMED = "performed", _("zrealizowane")
    NOT_PERFORMED = "not_performed", _("niezrealizowane")


CHOSEN_STATUSES = (
    RecipientStatus.ACCEPTED,
    RecipientStatus.PERFORMED,
    RecipientStatus.NOT_PERFORMED,
)


class InquiryRecipient(models.Model):
    """One artist an inquiry goes to. A separate row so US-5.2 can add up to 3 (D19); it carries
    that artist's own status and when they first opened the inquiry (US-5.3)."""

    inquiry = models.ForeignKey(Inquiry, on_delete=models.CASCADE, related_name="recipients")
    artist = models.ForeignKey(Artist, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(
        _("status"), max_length=16, choices=RecipientStatus.choices, default=RecipientStatus.NEW
    )
    read_at = models.DateTimeField(_("otwarto"), null=True, blank=True)
    # US-5.7: when both sides were asked "Czy występ się odbył?" (set once by the daily job)
    performance_asked_at = models.DateTimeField(_("zapytano o występ"), null=True, blank=True)

    class Meta:
        verbose_name = _("adresat zapytania")
        verbose_name_plural = _("adresaci zapytania")
        constraints = [
            models.UniqueConstraint(fields=("inquiry", "artist"), name="inquiry_recipient_unique")
        ]
        # the inbox: one artist's recipient rows (optionally one status); the sent time lives on
        # the inquiry and is joined by primary key, so this index serves the lookup (D138)
        indexes = [models.Index(fields=("artist", "status"), name="inqrecipient_inbox")]

    def __str__(self) -> str:
        return f"InquiryRecipient {self.pk}"

    @property
    def is_chosen(self) -> bool:
        """The offer the institution accepted, whatever happened after (D20, D22)."""
        return self.status in CHOSEN_STATUSES


class BillingForm(models.TextChoices):
    """How the artist bills the institution (D21). The price is always the gross amount."""

    VAT_INVOICE = "vat_invoice", _("faktura VAT")
    INVOICE_NO_VAT = "invoice_no_vat", _("faktura bez VAT")
    BILL = "bill", _("rachunek")


class DeclineReason(models.TextChoices):
    BUSY = "busy", _("termin zajęty")
    OUT_OF_AREA = "out_of_area", _("poza obszarem")
    OTHER = "other", _("inny")


class RecipientOffer(models.Model):
    """The offer one artist sent for an inquiry (US-5.4): one row per recipient, never changed
    by this story. Written only by `services.send_offer()`."""

    recipient = models.OneToOneField(
        InquiryRecipient, on_delete=models.CASCADE, related_name="offer_answer"
    )
    price_pln = models.DecimalField(_("cena brutto (zł)"), max_digits=10, decimal_places=2)
    billing_form = models.CharField(_("forma rozliczenia"), max_length=16, choices=BillingForm)
    includes = models.TextField(_("co obejmuje cena"), max_length=2000)
    conditions = models.TextField(_("warunki"), max_length=2000, blank=True)
    proposed_date = models.DateField(_("proponowany termin"), null=True, blank=True)
    valid_until = models.DateField(_("oferta ważna do"))
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = _("oferta artysty")
        verbose_name_plural = _("oferty artystów")
        constraints = [
            models.CheckConstraint(condition=models.Q(price_pln__gt=0), name="offer_price_gt_0")
        ]

    def __str__(self) -> str:
        return f"RecipientOffer {self.pk}"


class RecipientDecline(models.Model):
    """The reason an artist declined an inquiry (US-5.4). Written by `services.decline()`."""

    recipient = models.OneToOneField(
        InquiryRecipient, on_delete=models.CASCADE, related_name="decline_answer"
    )
    reason = models.CharField(_("powód"), max_length=16, choices=DeclineReason)
    comment = models.TextField(_("komentarz"), max_length=1000, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = _("odmowa artysty")
        verbose_name_plural = _("odmowy artystów")

    def __str__(self) -> str:
        return f"RecipientDecline {self.pk}"


class Side(models.TextChoices):
    INSTITUTION = "institution", _("placówka")
    ARTIST = "artist", _("artysta")


class PerformanceAnswer(models.Model):
    """One side's answer to "Czy występ się odbył?" (US-5.7, D22). Written only by
    `lifecycle.answer_performance()`. Only the institution's answer sets the recipient's final
    status; the artist's is stored and shown to both sides."""

    recipient = models.ForeignKey(
        InquiryRecipient, on_delete=models.CASCADE, related_name="performance_answers"
    )
    side = models.CharField(_("strona"), max_length=16, choices=Side)
    performed = models.BooleanField(_("występ się odbył"))
    answered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = _("odpowiedź o występie")
        verbose_name_plural = _("odpowiedzi o występie")
        constraints = [
            models.UniqueConstraint(fields=("recipient", "side"), name="performance_answer_unique")
        ]

    def __str__(self) -> str:
        return f"PerformanceAnswer {self.pk}"


MAX_MESSAGE_LENGTH = 1000


class Message(models.Model):
    """One short text message in the thread of an inquiry recipient row (US-5.6): one thread is
    one institution and one artist, so artists of the same inquiry never see each other's threads.
    Written only by `services.post_message()`. Not registered in the admin (D36). No attachments."""

    recipient = models.ForeignKey(
        InquiryRecipient, on_delete=models.CASCADE, related_name="messages"
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    side = models.CharField(_("strona"), max_length=16, choices=Side)
    body = models.TextField(_("treść"), max_length=MAX_MESSAGE_LENGTH)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = _("wiadomość")
        verbose_name_plural = _("wiadomości")
        # listing one thread in time order
        indexes = [models.Index(fields=("recipient", "created_at", "id"), name="message_thread")]

    def __str__(self) -> str:
        return f"Message {self.pk}"
