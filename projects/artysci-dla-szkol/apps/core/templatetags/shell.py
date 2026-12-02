"""Template helpers of the site shell (US-12.2)."""

from django import template
from django.utils.translation import gettext as _

register = template.Library()


def polish_plural(n: int) -> int:
    """Index of the Polish plural form: 0 for 1, 1 for 2-4 (not 12-14), 2 for the rest."""
    if n == 1:
        return 0
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return 1
    return 2


@register.filter
def unread_label(n: int) -> str:
    """ "1 nowe", "2 nowe", "5 nowych", "22 nowe": the unread count next to Zapytania. Source
    strings are Polish and there is no catalog (only language), so Django's two-form
    `blocktranslate count` would say "2 nowych"."""
    forms = (_("%(n)d nowe"), _("%(n)d nowe"), _("%(n)d nowych"))
    return forms[polish_plural(int(n))] % {"n": int(n)}
