from procrastinate.contrib.django import app

from apps.core.jobs import QUEUE_DEFAULT

from . import services


@app.periodic(cron="0 7 * * *")
@app.task(
    name="trust.check_insurance_expiry",
    queue=QUEUE_DEFAULT,
    queueing_lock="trust.check_insurance_expiry",
)
def check_insurance_expiry(timestamp: int) -> None:
    """Daily: expired OC statements stop counting (by date) and get one reminder each."""
    services.queue_insurance_reminders()
