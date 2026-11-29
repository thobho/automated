from urllib.parse import urlencode

from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def page_url(context, filters, number):
    """The catalog link of page `number` that keeps the current filters and the artists ticked
    for an inquiry (`selected`, US-5.2)."""
    url = filters.url(page=number)
    selected = context.get("selected") or []
    if not selected:
        return url
    extra = urlencode([("artysta", slug) for slug in selected])
    return f"{url}{'&' if '?' in url else '?'}{extra}"
