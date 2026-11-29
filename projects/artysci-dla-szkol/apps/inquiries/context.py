"""Template context for the navigation: the artist's unread inquiry count (US-5.3)."""

from . import services


def inbox_nav(request):
    """`inbox_unread`: a number for an artist account, else None (no inbox link). Not computed
    for anonymous visitors or admins, so their pages cost no extra query."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or user.is_staff or user.is_superuser:
        return {"inbox_unread": None}
    return {"inbox_unread": services.unread_count(user)}
