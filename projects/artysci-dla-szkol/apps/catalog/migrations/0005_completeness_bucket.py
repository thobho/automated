from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0004_search_terms"),
    ]

    operations = [
        # Existing rows get NULL (not computed yet). `rebuild_catalog` (run after migrate) fills it
        # from the live data when the artist has no unpublished changes (the draft equals the
        # snapshot); otherwise it stays NULL (sorted like 0) until the next "Opublikuj zmiany".
        migrations.AddField(
            model_name="catalogentry",
            name="completeness_bucket",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
    ]
