from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class Kind(models.TextChoices):
    """E-mail types of the catalog in docs/STORIES.md US-7.1 (plus system messages)."""

    LOGIN_CODE = "login_code", _("Link i kod logowania")
    EMAIL_CHANGE = "email_change", _("Potwierdzenie nowego adresu e-mail")
    EMAIL_CHANGE_NOTICE = "email_change_notice", _("Prośba o zmianę adresu e-mail")
    INSTITUTION_VERIFIED = "institution_verified", _("Placówka zweryfikowana")
    PROFILE_STATUS = "profile_status", _("Profil wygenerowany lub wymaga uwagi")
    PROFILE_PUBLISHED = "profile_published", _("Profil opublikowany lub wycofany")
    NEW_INQUIRY = "new_inquiry", _("Nowe zapytanie")
    INQUIRY_REMINDER = "inquiry_reminder", _("Przypomnienie po 48 h bez odpowiedzi")
    OFFER_RECEIVED = "offer_received", _("Otrzymano ofertę lub odmowę")
    OFFER_ACCEPTED = "offer_accepted", _("Oferta zaakceptowana")
    OTHER_ARTIST_CHOSEN = "other_artist_chosen", _("Wybrano innego artystę")
    INQUIRY_EXPIRED = "inquiry_expired", _("Zapytanie lub oferta wygasła")
    CANCELLED = "cancelled", _("Anulowanie")
    PERFORMANCE_CHECK = "performance_check", _("Czy występ się odbył?")
    THREAD_MESSAGE = "thread_message", _("Nowa wiadomość w wątku")
    NOTICE_MATCH = "notice_match", _("Nowe pasujące ogłoszenie")
    NOTICE_OFFER = "notice_offer", _("Nowa oferta do ogłoszenia")
    NOTICE_NO_OFFERS = "notice_no_offers", _("Termin ogłoszenia mija bez ofert")
    MODERATION_DECISION = "moderation_decision", _("Decyzja moderacji")
    INSURANCE_EXPIRED = "insurance_expired", _("Oświadczenie o ubezpieczeniu OC wygasło")


class OutboxEmail(models.Model):
    """One e-mail per event (D132). `event_key` is unique, so a repeated call sends nothing.

    `subject` and `body` are kept only until the message is sent or has finally failed; then they
    are emptied. The admin never shows them.
    """

    class Status(models.TextChoices):
        QUEUED = "queued", _("W kolejce")
        SENT = "sent", _("Wysłano")
        FAILED = "failed", _("Nie udało się")

    event_key = models.CharField(max_length=200, unique=True)
    kind = models.CharField(max_length=40, choices=Kind.choices)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    address = models.EmailField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED)
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error_class = models.CharField(max_length=100, blank=True)
    subject = models.CharField(max_length=255, blank=True)
    body = models.TextField(blank=True)
    html_body = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["status", "kind"])]

    def __str__(self) -> str:
        return f"{self.kind} #{self.pk} ({self.status})"
