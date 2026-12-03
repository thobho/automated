"""The home page (US-12.3): what the service is and what a school or an artist does next.

    context = home_context()  # artists for the teaser, search and share tags

The teaser comes from the catalog read model (`catalog.listing.teaser_cards`), so it shows only
publicly visible artists in the catalog's own order. Title, description and Open Graph reuse the
search helpers of T39 (`profiles.seo`). The page states no numbers about the service: the only
counts it could show would have to come from the database, and it shows none.
"""

from dataclasses import dataclass

from django.templatetags.static import static
from django.urls import reverse
from django.utils.translation import gettext as _


@dataclass(frozen=True)
class HomeMeta:
    title: str
    description: str
    canonical: str
    image: str


def meta() -> HomeMeta:
    from apps.profiles import seo

    return HomeMeta(
        title=_("Artyści dla szkół – koncerty, spektakle i warsztaty dla szkół i przedszkoli"),
        description=seo.trim_description(
            _(
                "Znajdź artystów na wydarzenia szkolne, zajęcia profilaktyczne i warsztaty. "
                "Wyślij zapytanie z terminem i budżetem, a artyści odpowiedzą ofertą."
            )
        ),
        canonical=seo.absolute_url(reverse("core:home")),
        image=seo.absolute_url(static(seo.DEFAULT_IMAGE)),
    )


def home_context() -> dict:
    from apps.catalog.listing import teaser_cards

    return {"artists": teaser_cards(), "meta": meta()}
