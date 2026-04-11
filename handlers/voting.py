import logging

import telegram
from telegram import Update
from telegram.ext import ContextTypes

from db.database import (
    get_date_options,
    get_date_votes,
    get_db,
    get_meetup_by_id,
    get_venue_votes,
    get_venues,
    set_venue_vote,
    toggle_date_vote,
)
from utils.formatters import (
    build_date_poll_keyboard,
    build_venue_poll_keyboard,
    format_date_poll,
    format_venue_poll,
)

logger = logging.getLogger(__name__)


async def handle_vote_date(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles a tap on a date poll button. Toggles the vote and edits the poll in-place."""
    query = update.callback_query
    await query.answer()  # Acknowledge immediately to avoid the loading spinner timeout

    try:
        _, meetup_id_str, option_id_str = query.data.split(":")
        meetup_id = int(meetup_id_str)
        option_id = int(option_id_str)
    except (ValueError, AttributeError):
        logger.warning("Invalid vote_date callback data: %s", query.data)
        return

    db = get_db(context)
    meetup = await get_meetup_by_id(db, meetup_id)

    if not meetup or meetup.status != "voting":
        await query.answer("This poll is no longer active.", show_alert=True)
        return

    user = query.from_user
    added = await toggle_date_vote(db, meetup_id, option_id, user.id, user.full_name)
    action = "voted for" if added else "removed vote from"
    logger.info("User %s %s date option %d in meetup %d", user.full_name, action, option_id, meetup_id)

    # Re-fetch and re-render the poll
    options = await get_date_options(db, meetup_id)
    votes = await get_date_votes(db, meetup_id)
    text = format_date_poll(meetup, options, votes)
    keyboard = build_date_poll_keyboard(meetup_id, options)

    try:
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="HTML")
    except telegram.error.BadRequest as e:
        if "Message is not modified" in str(e):
            pass  # Race condition: two users voted at the same moment — harmless
        else:
            logger.error("Error editing date poll message: %s", e)


async def handle_vote_venue(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles a tap on a venue poll button. Sets the vote (radio) and edits the poll in-place."""
    query = update.callback_query
    await query.answer()

    try:
        _, meetup_id_str, venue_id_str = query.data.split(":")
        meetup_id = int(meetup_id_str)
        venue_id = int(venue_id_str)
    except (ValueError, AttributeError):
        logger.warning("Invalid vote_venue callback data: %s", query.data)
        return

    db = get_db(context)
    meetup = await get_meetup_by_id(db, meetup_id)

    if not meetup or meetup.status != "voting":
        await query.answer("This poll is no longer active.", show_alert=True)
        return

    user = query.from_user
    await set_venue_vote(db, meetup_id, venue_id, user.id, user.full_name)
    logger.info("User %s voted for venue %d in meetup %d", user.full_name, venue_id, meetup_id)

    # Re-fetch and re-render
    venues = await get_venues(db, meetup_id)
    votes = await get_venue_votes(db, meetup_id)
    text = format_venue_poll(meetup, venues, votes)
    keyboard = build_venue_poll_keyboard(meetup_id, venues)

    try:
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="HTML")
    except telegram.error.BadRequest as e:
        if "Message is not modified" in str(e):
            pass
        else:
            logger.error("Error editing venue poll message: %s", e)
