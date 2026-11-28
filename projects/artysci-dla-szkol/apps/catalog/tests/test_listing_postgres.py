"""The list is filtered, ordered and paginated by PostgreSQL (T56, US-4.7); skipped on SQLite.

The Python implementation (`filters._row_matches`, `listing.ranked_ids`) stays as the fallback and
as the reference: the SQL must give the same ids in the same order.
"""

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from apps.catalog import fake, filters, listing
from apps.catalog.filters import Filters
from apps.catalog.models import CatalogEntry

pytestmark = [
    pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL"),
    pytest.mark.django_db,
]

CASES = [
    Filters(),
    Filters(wojewodztwo="mazowieckie"),
    Filters(rodzaj="theatre"),
    Filters(wiek="grades_4_6"),
    Filters(cena_max=800),
    Filters(czas_max=60),
    Filters(cena_max=1500, czas_max=90),
    Filters(wojewodztwo="malopolskie", cena_max=2000, rodzaj="music"),
    Filters(q="syntetyczny"),
    Filters(q="syntetyczmy", cena_max=2500),
    Filters(q="oferta"),
]


@pytest.fixture
def rows():
    fake.create_fake_entries(120, seed=3)
    return CatalogEntry.objects.all()


def _python_filter_ids(entries, flt: Filters) -> set[int]:
    values = entries.values_list("pk", "voivodeships", "age_groups", "topics", "forms", "offers")
    keep = {row[0] for row in values if filters._row_matches(row, flt)}
    if flt.rodzaj:
        keep &= set(entries.filter(artist_type=flt.rodzaj).values_list("pk", flat=True))
    return keep


def _real_slugs(rows):
    first = rows.first()
    return first.topics[0]["slug"], first.forms[0]["slug"]


def test_sql_filters_match_the_python_reference(rows):
    topic, form = _real_slugs(rows)
    cases = [
        *CASES,
        Filters(tematyka=topic),
        Filters(forma=form),
        Filters(tematyka=topic, forma=form, cena_max=3000),
    ]
    for flt in cases:
        expected = _python_filter_ids(rows, flt)
        got = set(filters._apply_postgres(rows, flt).values_list("pk", flat=True))
        if flt.rodzaj:
            got &= set(rows.filter(artist_type=flt.rodzaj).values_list("pk", flat=True))
        assert got == expected, flt


def test_sql_order_matches_the_python_order(rows):
    for flt in CASES:
        narrowed = filters.apply(listing.public_entries(), flt)
        assert list(listing.ranked_queryset(narrowed, flt.q)) == listing.ranked_ids(
            narrowed, flt.q
        ), flt


def test_the_order_follows_the_day(rows, monkeypatch):
    from datetime import date

    from apps.catalog import ordering

    for day in (date(2026, 12, 1), date(2026, 12, 2)):
        monkeypatch.setattr(ordering, "today", lambda day=day: day)
        narrowed = listing.public_entries()
        assert list(listing.ranked_queryset(narrowed)) == listing.ranked_ids(narrowed)


def test_a_filtered_request_fetches_one_page_in_a_bounded_number_of_queries(rows):
    url = "/artysci/?cena_max=3000&q=syntetyczny&strona=2"
    Client(HTTP_HOST="localhost").get(url)  # warm-up: dictionaries, content types
    with CaptureQueriesContext(connection) as queries:
        response = Client(HTTP_HOST="localhost").get(url)
    assert response.status_code == 200
    assert len(queries) <= 25
    page_queries = [q["sql"] for q in queries if 'FROM "catalog_catalogentry"' in q["sql"]]
    ranking = [q for q in page_queries if "ORDER BY" in q and "LIMIT" in q]
    assert len(ranking) == 1 and "LIMIT 24 OFFSET 24" in ranking[0]
    assert all("LIMIT" in q or "COUNT(" in q or "WHERE" in q for q in page_queries)
    assert len(response.context["page"].cards) <= listing.PAGE_SIZE


def test_the_filter_indexes_exist():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'catalog_catalogentry' "
            "AND indexname LIKE 'catalog_entry_%_gin'"
        )
        assert {row[0] for row in cursor.fetchall()} == {
            "catalog_entry_voivodeships_gin",
            "catalog_entry_age_groups_gin",
            "catalog_entry_topics_gin",
            "catalog_entry_forms_gin",
        }


def test_a_containment_filter_can_use_its_index(rows):
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL enable_seqscan = off")
        plan = str(CatalogEntry.objects.filter(voivodeships__contains=["mazowieckie"]).explain())
    assert "catalog_entry_voivodeships_gin" in plan
