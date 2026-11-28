"""Load test of the catalog list on PostgreSQL with 10 000 synthetic entries (T56, US-4.7).

Skipped on SQLite (CI sets DATABASE_URL). `CATALOG_LOAD_COUNT` lowers the row count for a quick
local run.
"""

import os

import pytest
from django.core.management import call_command
from django.db import connection

from apps.catalog import fake, loadtest

COUNT = int(os.environ.get("CATALOG_LOAD_COUNT", "10000"))

pytestmark = [
    pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL"),
    pytest.mark.django_db(transaction=False),
]


@pytest.fixture(scope="module")
def filled(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        fake.create_fake_entries(COUNT, seed=0)
        with connection.cursor() as cursor:
            cursor.execute("ANALYZE catalog_catalogentry")
        yield
        fake.delete_fake_entries()


def test_query_mix_p95_is_below_one_second(filled, capsys):
    report = loadtest.run()
    with capsys.disabled():
        print("\n" + report.render())
    assert not loadtest.unexpected(report)
    assert report.count >= 100
    assert report.passed, report.render()


def test_the_gate_fails_with_a_tiny_threshold(filled):
    report = loadtest.run(threshold_ms=0.001, repeat=1)
    assert not report.passed
    assert report.slowest()[0].url in report.render()


def test_command_exits_non_zero_and_names_the_slowest(filled, capsys):
    from django.core.management.base import CommandError

    with pytest.raises(CommandError, match="not below"):
        call_command("catalog_load_test", "--threshold-ms=0.001", "--repeat=1")
    assert "slowest:" in capsys.readouterr().out
