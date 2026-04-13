import logging

import telegram
from telegram import Update
from telegram.ext import ContextTypes

from db.database import (
    get_db,
    get_meetup_by_id,
    get_rsvps,
    get_venue_by_id,
    is_rsvp_locked,
    upsert_rsvp,
)
from utils.formatters import build_rsvp_keyboard, format_confirmation_card

logger = logging.getLogger(__name__)


async def handle_rsvp(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles taps on Going / Maybe / Not Going buttons on the confirmation card."""
    query = update.callback_query
    await query.answer()  # Acknowledge immediately

    try:
        _, meetup_id_str, status = query.data.split(":")
        meetup_id = int(meetup_id_str)
    except (ValueError, AttributeError):
        logger.warning("Invalid rsvp callback data: %s", query.data)
        return

    if status not in ("going", "not_going", "maybe"):
        logger.warning("Unknown RSVP status: %s", status)
        return

    db = get_db(context)
    meetup = await get_meetup_by_id(db, meetup_id)

    if not meetup or meetup.status != "confirmed":
        await query.answer("This meetup is no longer active.", show_alert=True)
        return

    # Check time-based RSVP lock (within 1 hour of meetup)
    if await is_rsvp_locked(db, meetup_id):
        await query.answer(
            "RSVPs are locked — the meetup starts in less than 1 hour!",
            show_alert=True,
        )
        return

    user = query.from_user
    await upsert_rsvp(db, meetup_id, user.id, user.full_name, status)
    logger.info("User %s RSVP'd '%s' to meetup %d", user.full_name, status, meetup_id)

    # Re-render the confirmation card in-place
    venue = await get_venue_by_id(db, meetup.confirmed_venue_id) if meetup.confirmed_venue_id else None
    rsvps = await get_rsvps(db, meetup_id)
    text = format_confirmation_card(meetup, venue, rsvps)
    keyboard = build_rsvp_keyboard(meetup_id)

    try:
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="HTML")
    except telegram.error.BadRequest as e:
        if "Message is not modified" in str(e):
            pass  # Race condition — harmless
        else:
            logger.error("Error editing RSVP card: %s", e)
