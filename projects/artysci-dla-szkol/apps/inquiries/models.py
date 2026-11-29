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


class InquiryRecipient(models.Model):
    """One artist an inquiry goes to. A separate row so US-5.2 can add up to 3 (D19)."""

    inquiry = models.ForeignKey(Inquiry, on_delete=models.CASCADE, related_name="recipients")
    artist = models.ForeignKey(Artist, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = _("adresat zapytania")
        verbose_name_plural = _("adresaci zapytania")
        constraints = [
            models.UniqueConstraint(fields=("inquiry", "artist"), name="inquiry_recipient_unique")
        ]

    def __str__(self) -> str:
        return f"InquiryRecipient {self.pk}"
