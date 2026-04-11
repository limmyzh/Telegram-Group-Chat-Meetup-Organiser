import logging
from typing import TYPE_CHECKING

logger = logging.getLogger(__name__)


async def send_reminder_24h(meetup_id: int) -> None:
    """Sends the 24-hour pre-meetup reminder to the group."""
    from services.scheduler import _app  # imported inside function to avoid circular import
    from db.database import get_confirmed_meetups, get_meetup_by_id, get_venue_by_id, get_rsvps
    from utils.formatters import format_24h_reminder

    if _app is None:
        logger.error("send_reminder_24h called but _app is not set")
        return

    db = _app.bot_data["db"]
    meetup = await get_meetup_by_id(db, meetup_id)
    if not meetup or meetup.status != "confirmed":
        logger.info("Skipping 24h reminder for meetup %d — status: %s", meetup_id, meetup.status if meetup else "not found")
        return

    venue = await get_venue_by_id(db, meetup.confirmed_venue_id) if meetup.confirmed_venue_id else None
    rsvps = await get_rsvps(db, meetup_id)

    msg_lines = [format_24h_reminder(meetup, venue)]
    going = rsvps.get("going", [])
    maybe = rsvps.get("maybe", [])
    if going or maybe:
        msg_lines.append("")
        if going:
            msg_lines.append(f"✅ Going ({len(going)}): {', '.join(going)}")
        if maybe:
            msg_lines.append(f"❓ Maybe ({len(maybe)}): {', '.join(maybe)}")

    msg = "\n".join(msg_lines)
    try:
        await _app.bot.send_message(meetup.group_id, msg, parse_mode="HTML")
        logger.info("Sent 24h reminder for meetup %d to group %d", meetup_id, meetup.group_id)
    except Exception as e:
        logger.error("Failed to send 24h reminder for meetup %d: %s", meetup_id, e)


async def send_reminder_1h(meetup_id: int) -> None:
    """Sends the 1-hour pre-meetup reminder. RSVP lock is time-based, not triggered here."""
    from services.scheduler import _app
    from db.database import get_meetup_by_id, get_venue_by_id
    from utils.formatters import format_1h_reminder

    if _app is None:
        logger.error("send_reminder_1h called but _app is not set")
        return

    db = _app.bot_data["db"]
    meetup = await get_meetup_by_id(db, meetup_id)
    if not meetup or meetup.status != "confirmed":
        logger.info("Skipping 1h reminder for meetup %d — status: %s", meetup_id, meetup.status if meetup else "not found")
        return

    venue = await get_venue_by_id(db, meetup.confirmed_venue_id) if meetup.confirmed_venue_id else None
    msg = format_1h_reminder(meetup, venue)
    try:
        await _app.bot.send_message(meetup.group_id, msg, parse_mode="HTML")
        logger.info("Sent 1h reminder for meetup %d to group %d", meetup_id, meetup.group_id)
    except Exception as e:
        logger.error("Failed to send 1h reminder for meetup %d: %s", meetup_id, e)
