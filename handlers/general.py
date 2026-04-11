import logging

from telegram import Update
from telegram.ext import ContextTypes

from db.database import (
    get_active_meetup,
    get_date_options,
    get_date_votes,
    get_db,
    get_recent_meetups,
    get_rsvps,
    get_venue_votes,
    get_venues,
)
from utils.formatters import format_help_text, format_history_item, format_meetup_summary

logger = logging.getLogger(__name__)


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.type not in ("group", "supergroup"):
        await update.message.reply_text("Please use this bot in a group chat.")
        return

    db = get_db(context)
    group_id = update.effective_chat.id
    meetup = await get_active_meetup(db, group_id)

    if not meetup:
        await update.message.reply_text(
            "No active meetup. Use /newmeetup to create one."
        )
        return

    options = await get_date_options(db, meetup.id)
    venues = await get_venues(db, meetup.id)
    votes_by_option = await get_date_votes(db, meetup.id)
    votes_by_venue = await get_venue_votes(db, meetup.id)
    rsvps = await get_rsvps(db, meetup.id) if meetup.status == "confirmed" else None

    text = format_meetup_summary(meetup, options, venues, votes_by_option, votes_by_venue, rsvps)
    await update.message.reply_text(text, parse_mode="HTML")


async def history(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.type not in ("group", "supergroup"):
        await update.message.reply_text("Please use this bot in a group chat.")
        return

    db = get_db(context)
    group_id = update.effective_chat.id
    meetups = await get_recent_meetups(db, group_id, limit=5)

    if not meetups:
        await update.message.reply_text("No meetup history yet for this group.")
        return

    lines = ["<b>📜 Meetup History — this group</b>", ""]
    for i, m in enumerate(meetups, start=1):
        lines.append(format_history_item(m, i))

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(format_help_text(), parse_mode="HTML")
