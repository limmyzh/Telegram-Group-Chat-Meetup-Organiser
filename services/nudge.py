import logging
import os
from datetime import datetime, timedelta

import pytz

logger = logging.getLogger(__name__)

TIMEZONE = os.getenv("TIMEZONE", "Asia/Singapore")
NUDGE_INTERVAL_HOURS = int(os.getenv("NUDGE_INTERVAL_HOURS", "24"))


async def auto_nudge_job() -> None:
    """
    Runs on an IntervalTrigger (every 6 hours).
    For each group with a meetup in voting status, sends a nudge if the last
    nudge was more than NUDGE_INTERVAL_HOURS ago (default 24h).
    """
    from services.scheduler import _app  # imported inside function to avoid circular import at module level
    from db.database import (
        get_all_active_meetups,
        get_date_options,
        get_date_votes,
        get_venues,
        get_venue_votes,
        get_last_nudge,
        log_nudge,
    )
    from utils.formatters import format_nudge_message

    if _app is None:
        logger.error("auto_nudge_job called but _app is not set")
        return

    db = _app.bot_data["db"]
    tz = pytz.timezone(TIMEZONE)
    now = datetime.now(tz)

    active_meetups = await get_all_active_meetups(db)
    # Only nudge on voting meetups (drafting ones haven't started polls yet)
    voting_meetups = [m for m in active_meetups if m.status == "voting"]

    for meetup in voting_meetups:
        # Check cooldown via nudge_log
        last_nudge_iso = await get_last_nudge(db, meetup.id)
        if last_nudge_iso:
            last_nudge_dt = datetime.fromisoformat(last_nudge_iso)
            if last_nudge_dt.tzinfo is None:
                last_nudge_dt = tz.localize(last_nudge_dt)
            elapsed = (now - last_nudge_dt).total_seconds()
            if elapsed < NUDGE_INTERVAL_HOURS * 3600:
                continue  # too soon to nudge again

        # Determine who hasn't voted
        options = await get_date_options(db, meetup.id)
        votes_by_option = await get_date_votes(db, meetup.id)
        venues = await get_venues(db, meetup.id)
        votes_by_venue = await get_venue_votes(db, meetup.id)

        # Collect all voters
        all_date_voters: set[str] = set()
        for voters in votes_by_option.values():
            all_date_voters.update(voters)

        all_venue_voters: set[str] = set()
        for voters in votes_by_venue.values():
            all_venue_voters.update(voters)

        # We don't have a roster of group members in the DB, so we can only
        # report that not everyone has voted. The nudge just mentions "votes needed".
        non_date_voters: list[str] = []   # Would need member tracking to populate
        non_venue_voters: list[str] = []

        msg = format_nudge_message(meetup, non_date_voters, non_venue_voters)

        # Build a more useful message showing vote counts
        count_date = len(all_date_voters)
        count_venue = len(all_venue_voters)
        vote_summary_lines = []
        if options:
            vote_summary_lines.append(f"📅 Date votes so far: {count_date} member(s)")
        if len(venues) > 1:
            vote_summary_lines.append(f"📍 Venue votes so far: {count_venue} member(s)")

        full_msg = (
            f"👋 <b>Still waiting on votes for {_esc(meetup.title)}!</b>\n\n"
            + "\n".join(vote_summary_lines)
            + "\n\nUse the polls above to cast your vote, or /status to see the current standings."
        )

        try:
            await _app.bot.send_message(meetup.group_id, full_msg, parse_mode="HTML")
            await log_nudge(db, meetup.id)
            logger.info("Auto-nudge sent for meetup %d in group %d", meetup.id, meetup.group_id)
        except Exception as e:
            logger.error("Auto-nudge failed for meetup %d: %s", meetup.id, e)


def _esc(text: str) -> str:
    if not text:
        return ""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
