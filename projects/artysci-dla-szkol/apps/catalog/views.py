import re

from django.http import Http404
from django.shortcuts import render
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe

from apps.accounts.roles import can_create_inquiry
from apps.inquiries.services import MAX_ARTISTS

from . import filters as filters_module
from . import listing

_SLUG = re.compile(r"[-\w]{1,100}")


def _selection(request, page) -> dict:
    """The artists ticked for one inquiry (US-5.2, D19), kept in the URL as `artysta=<slug>` so
    filters and pages keep them. Only institution users get checkboxes. The URL value is only
    echoed back (escaped) and capped here; the inquiry form checks the artists again."""
    if not can_create_inquiry(request.user):
        return {"can_inquire": False, "selected": []}
    selected: list[str] = []
    for slug in request.GET.getlist("artysta"):
        if _SLUG.fullmatch(slug) and slug not in selected:
            selected.append(slug)
    selected = selected[:MAX_ARTISTS]
    on_page = {card.slug for card in page.cards}
    return {
        "can_inquire": True,
        "selected": selected,
        "selected_off_page": [s for s in selected if s not in on_page],
        "selected_count": len(selected),
        "limit_reached": len(selected) >= MAX_ARTISTS,
        "max_artists": MAX_ARTISTS,
    }


# `no-cache` like the profile page: a cache must ask first, so a withdrawal shows at once.
@cache_control(no_cache=True)
@require_safe
def catalog_list(request):
    filters = filters_module.parse(request.GET)
    page = listing.cards_page(request.GET.get("strona"), filters)
    if page is None:
        raise Http404
    if request.method == "GET":
        filters_module.record_search(filters, page.total, page.number)
    context = {
        **_selection(request, page),
        "page": page,
        "filters": filters,
        "options": filters_module.options(filters),
        "found": filters_module.found_text(page.total),
        "filtered": bool(filters.active()),
    }
    if not page.cards and context["filtered"]:
        context["active_links"] = filters_module.active_links(filters)
        context["notice_url"] = filters_module.notice_url(filters)
    return render(request, "catalog/list.html", context)
