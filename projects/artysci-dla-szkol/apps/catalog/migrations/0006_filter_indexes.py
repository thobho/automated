from django.db import migrations

COLUMNS = ("voivodeships", "age_groups", "topics", "forms")


def add_indexes(apps, schema_editor):
    """PostgreSQL only (US-4.7, D127): GIN indexes on the JSON lists serve the `@>` containment
    that the filters use. `jsonb_path_ops` is smaller and faster for `@>` than the default
    operator class. SQLite (the local test fallback) matches these filters in Python."""
    if schema_editor.connection.vendor != "postgresql":
        return
    for column in COLUMNS:
        schema_editor.execute(
            f"CREATE INDEX IF NOT EXISTS catalog_entry_{column}_gin "
            f"ON catalog_catalogentry USING gin ({column} jsonb_path_ops)"
        )


def drop_indexes(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    for column in COLUMNS:
        schema_editor.execute(f"DROP INDEX IF EXISTS catalog_entry_{column}_gin")


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0005_completeness_bucket"),
    ]

    operations = [migrations.RunPython(add_indexes, drop_indexes)]
