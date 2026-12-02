"""Template context for the site shell (US-12.2): which menu item is the current page (for
`aria-current`) and the contact address for the footer."""

from django.conf import settings

# (namespace, url_name) -> menu key; url_name None means any page of the namespace.
_CURRENT = {
    ("core", "home"): "home",
    ("catalog", None): "catalog",
    ("inquiries", None): "inquiries",
    ("accounts", "settings"): "settings",
    ("accounts", "login"): "login",
}


def current_section(request) -> str:
    """The menu key of the page being shown, or "" when the page is not in the menu."""
    match = getattr(request, "resolver_match", None)
    if match is None:
        return ""
    namespace = match.namespaces[0] if match.namespaces else ""
    return _CURRENT.get((namespace, match.url_name)) or _CURRENT.get((namespace, None), "")


def site_shell(request):
    return {"nav_current": current_section(request), "contact_email": settings.CONTACT_EMAIL}
