from procrastinate.contrib.django import app

from apps.core.jobs import QUEUE_DEFAULT, QUEUE_EMAIL, default_retry

from . import lifecycle, services


@app.task(name="inquiries.send_thread_digest", queue=QUEUE_EMAIL, retry=default_retry(3))
def send_thread_digest(recipient_id: int, user_id: int, first_message_id: int) -> None:
    """End of a 15-minute thread window (D27): one e-mail for the messages that came in after the
    first one. Only ids are job arguments. Safe to run twice (the event key is unique)."""
    services.send_thread_digest(recipient_id, user_id, first_message_id)


@app.periodic(cron="7 * * * *")
@app.task(
    name="inquiries.send_reminders", queue=QUEUE_DEFAULT, queueing_lock="inquiries.send_reminders"
)
def send_reminders(timestamp: int) -> None:
    """Hourly: an artist who has not answered 48 hours after the inquiry gets one reminder."""
    lifecycle.send_reminders()


@app.periodic(cron="22 * * * *")
@app.task(
    name="inquiries.expire_overdue", queue=QUEUE_DEFAULT, queueing_lock="inquiries.expire_overdue"
)
def expire_overdue(timestamp: int) -> None:
    """Hourly: inquiries unanswered for 14 days and offers past their validity expire."""
    lifecycle.expire_overdue()


@app.periodic(cron="30 6 * * *")  # 07:30 / 08:30 in Europe/Warsaw
@app.task(
    name="inquiries.ask_performance_questions",
    queue=QUEUE_DEFAULT,
    queueing_lock="inquiries.ask_performance_questions",
)
def ask_performance_questions(timestamp: int) -> None:
    """Daily: the day after the performance both sides are asked whether it took place."""
    lifecycle.ask_performance_questions()
