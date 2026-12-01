from procrastinate.contrib.django import app

from apps.core.jobs import QUEUE_DEFAULT

from . import lifecycle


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
