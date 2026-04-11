import logging
import os
from datetime import datetime, timedelta
from typing import Optional

import pytz
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.jobstores.base import JobLookupError

logger = logging.getLogger(__name__)

TIMEZONE = os.getenv("TIMEZONE", "Asia/Singapore")

# Module-level references — set once during post_init, then used by scheduler jobs
# to access the bot and DB without serialization issues.
_scheduler: Optional[AsyncIOScheduler] = None
_app = None


def get_scheduler() -> Optional[AsyncIOScheduler]:
    return _scheduler


async def init_scheduler(app) -> None:
    """Called from Application.post_init after DB is ready."""
    global _scheduler, _app
    _app = app

    tz = pytz.timezone(TIMEZONE)
    _scheduler = AsyncIOScheduler(timezone=tz)

    # Auto-nudge runs every 6 hours; the nudge_log enforces the 24h per-group cooldown
    _scheduler.add_job(
        _auto_nudge_wrapper,
        IntervalTrigger(hours=6),
        id="auto_nudge",
        replace_existing=True,
    )

    _scheduler.start()
    logger.info("Scheduler started (timezone: %s)", TIMEZONE)

    await reschedule_pending_reminders(app)


async def _auto_nudge_wrapper() -> None:
    """Thin wrapper so the import happens at call time (avoids circular import)."""
    from services.nudge import auto_nudge_job
    await auto_nudge_job()


async def shutdown_scheduler() -> None:
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Scheduler shut down")


async def reschedule_pending_reminders(app) -> None:
    """
    Re-registers DateTrigger reminder jobs for all confirmed meetups whose
    reminder times are still in the future. Called at startup so jobs lost
    during a container restart are restored from the persistent DB.
    """
    from db.database import get_confirmed_meetups
    from services.reminders import send_reminder_24h, send_reminder_1h

    db = app.bot_data["db"]
    confirmed_meetups = await get_confirmed_meetups(db)
    tz = pytz.timezone(TIMEZONE)
    now = datetime.now(tz)

    rescheduled = 0
    for meetup in confirmed_meetups:
        if not meetup.confirmed_date:
            continue
        meetup_dt = datetime.fromisoformat(meetup.confirmed_date)
        if meetup_dt.tzinfo is None:
            meetup_dt = tz.localize(meetup_dt)

        reminder_24h = meetup_dt - timedelta(hours=24)
        reminder_1h = meetup_dt - timedelta(hours=1)

        if reminder_24h > now:
            _scheduler.add_job(
                send_reminder_24h,
                DateTrigger(run_date=reminder_24h),
                id=f"reminder_24h_{meetup.id}",
                kwargs={"meetup_id": meetup.id},
                replace_existing=True,
            )
            rescheduled += 1

        if reminder_1h > now:
            _scheduler.add_job(
                send_reminder_1h,
                DateTrigger(run_date=reminder_1h),
                id=f"reminder_1h_{meetup.id}",
                kwargs={"meetup_id": meetup.id},
                replace_existing=True,
            )
            rescheduled += 1

    logger.info("Rescheduled %d reminder job(s) for %d confirmed meetup(s)", rescheduled, len(confirmed_meetups))


async def schedule_reminders(app, meetup_id: int, confirmed_date_iso: str) -> None:
    """
    Called immediately after a meetup is confirmed.
    Registers 24h and 1h DateTrigger reminder jobs.
    """
    from services.reminders import send_reminder_24h, send_reminder_1h

    tz = pytz.timezone(TIMEZONE)
    meetup_dt = datetime.fromisoformat(confirmed_date_iso)
    if meetup_dt.tzinfo is None:
        meetup_dt = tz.localize(meetup_dt)

    now = datetime.now(tz)
    reminder_24h = meetup_dt - timedelta(hours=24)
    reminder_1h = meetup_dt - timedelta(hours=1)

    if reminder_24h > now:
        _scheduler.add_job(
            send_reminder_24h,
            DateTrigger(run_date=reminder_24h),
            id=f"reminder_24h_{meetup_id}",
            kwargs={"meetup_id": meetup_id},
            replace_existing=True,
        )
        logger.info("Scheduled 24h reminder for meetup %d at %s", meetup_id, reminder_24h)

    if reminder_1h > now:
        _scheduler.add_job(
            send_reminder_1h,
            DateTrigger(run_date=reminder_1h),
            id=f"reminder_1h_{meetup_id}",
            kwargs={"meetup_id": meetup_id},
            replace_existing=True,
        )
        logger.info("Scheduled 1h reminder for meetup %d at %s", meetup_id, reminder_1h)


def cancel_meetup_jobs(meetup_id: int) -> None:
    """Remove scheduled reminder jobs for a cancelled meetup."""
    if _scheduler is None:
        return
    for job_id in [f"reminder_24h_{meetup_id}", f"reminder_1h_{meetup_id}"]:
        try:
            _scheduler.remove_job(job_id)
            logger.info("Cancelled scheduler job: %s", job_id)
        except JobLookupError:
            pass  # Job already fired or was never scheduled
