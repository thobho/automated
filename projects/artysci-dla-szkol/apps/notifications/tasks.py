from procrastinate.contrib.django import app

from apps.core.jobs import QUEUE_EMAIL, default_retry

from . import services


@app.task(
    name="notifications.send_email",
    queue=QUEUE_EMAIL,
    # Procrastinate counts retries, not runs: max_attempts=4 gives 1 run + 4 retries = 5 attempts.
    retry=default_retry(max_attempts=services.MAX_ATTEMPTS - 1),
)
def send_email(outbox_id: int) -> None:
    """Send one outbox record. Only the record id is a job argument: no address, no text."""
    services.send_queued(outbox_id)
