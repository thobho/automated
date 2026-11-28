"""Send log in the Django admin (D100): read-only, never shows subject or body."""

from django.contrib import admin

from .models import OutboxEmail

FIELDS = (
    "address",
    "user",
    "kind",
    "status",
    "attempts",
    "created_at",
    "last_attempt_at",
    "sent_at",
    "last_error_class",
    "event_key",
)


@admin.register(OutboxEmail)
class OutboxEmailAdmin(admin.ModelAdmin):
    list_display = (
        "address",
        "kind",
        "status",
        "attempts",
        "created_at",
        "last_attempt_at",
        "sent_at",
    )
    list_filter = ("kind", "status")
    search_fields = ("address",)
    fields = FIELDS
    readonly_fields = FIELDS
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
