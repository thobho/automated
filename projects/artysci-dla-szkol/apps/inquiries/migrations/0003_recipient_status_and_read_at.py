from django.db import migrations, models


class Migration(migrations.Migration):
    """Per-recipient status and read time (US-5.3). Existing rows get the default `new`, which is
    right for every recipient of an already sent inquiry (nothing could answer before US-5.4)."""

    dependencies = [
        ("inquiries", "0002_sent_at_and_new_status"),
    ]

    operations = [
        migrations.AddField(
            model_name="inquiryrecipient",
            name="status",
            field=models.CharField(
                choices=[
                    ("new", "nowe"),
                    ("offer_sent", "oferta wysłana"),
                    ("declined", "odrzucone przez artystę"),
                    ("accepted", "zaakceptowane"),
                    ("rejected", "odrzucone przez placówkę"),
                    ("expired", "wygasłe"),
                    ("cancelled", "anulowane"),
                    ("performed", "zrealizowane"),
                    ("not_performed", "niezrealizowane"),
                ],
                default="new",
                max_length=16,
                verbose_name="status",
            ),
        ),
        migrations.AddField(
            model_name="inquiryrecipient",
            name="read_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="otwarto"),
        ),
        migrations.AddIndex(
            model_name="inquiryrecipient",
            index=models.Index(fields=["artist", "status"], name="inqrecipient_inbox"),
        ),
    ]
