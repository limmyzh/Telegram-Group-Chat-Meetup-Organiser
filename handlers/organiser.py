import logging
from typing import Optional

import telegram
from telegram import Update
from telegram.ext import (
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from db.database import (
    get_active_meetup,
    get_date_options,
    get_date_votes,
    get_db,
    get_last_nudge,
    get_meetup_by_id,
    get_rsvps,
    get_venue_by_id,
    get_venue_votes,
    get_venues,
    log_nudge,
    update_meetup_confirmed,
    update_meetup_status,
)
from services.scheduler import cancel_meetup_jobs, schedule_reminders
from utils.formatters import (
    build_date_poll_keyboard,
    build_rsvp_keyboard,
    build_venue_poll_keyboard,
    format_confirm_results,
    format_confirmation_card,
    format_date_poll,
    format_venue_poll,
)

logger = logging.getLogger(__name__)

# ConversationHandler states for /confirm
CONFIRM_CHOICE, DATE_CHOICE, VENUE_CHOICE = range(3)


def _esc(text: str) -> str:
    if not text:
        return ""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _is_group(update: Update) -> bool:
    return update.effective_chat.type in ("group", "supergroup")


async def _require_organiser(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Guard helper. Returns the active meetup if all checks pass, else sends
    an error reply and returns None.
    """
    if not _is_group(update):
        await update.message.reply_text("Please use this bot in a group chat.")
        return None

    db = get_db(context)
    meetup = await get_active_meetup(db, update.effective_chat.id)

    if not meetup:
        await update.message.reply_text("No active meetup.")
        return None

    if update.effective_user.id != meetup.organiser_id:
        await update.message.reply_text(
            f"⛔ Only {_esc(meetup.organiser_name)} (the organiser) can do this.",
            parse_mode="HTML",
        )
        return None

    return meetup


# ---------------------------------------------------------------------------
# /startpoll
# ---------------------------------------------------------------------------

async def startpoll(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    meetup = await _require_organiser(update, context)
    if not meetup:
        return

    if meetup.status != "drafting":
        await update.message.reply_text(
            f"The meetup is already in '{meetup.status}' status. "
            "Use /editdates to reset and re-open voting."
        )
        return

    db = get_db(context)
    options = await get_date_options(db, meetup.id)

    if not options:
        await update.message.reply_text(
            "❌ No date options yet. Use /suggestdate to add some first."
        )
        return

    venues = await get_venues(db, meetup.id)

    # Send date poll
    votes_by_option = await get_date_votes(db, meetup.id)
    date_poll_text = format_date_poll(meetup, options, votes_by_option)
    keyboard = build_date_poll_keyboard(meetup.id, options)
    await update.message.reply_text(date_poll_text, reply_markup=keyboard, parse_mode="HTML")

    # Handle venues
    if len(venues) == 0:
        await update.message.reply_text(
            "No venues suggested yet. Use /suggestvenue to add venues, "
            "or /confirm to lock in a date without a venue."
        )
    elif len(venues) == 1:
        # Auto-assign the only venue
        await update.message.reply_text(
            f"📍 Only one venue suggested — <b>{_esc(venues[0].name)}</b> will be used automatically.",
            parse_mode="HTML",
        )
    else:
        # Post venue poll
        votes_by_venue = await get_venue_votes(db, meetup.id)
        venue_poll_text = format_venue_poll(meetup, venues, votes_by_venue)
        venue_keyboard = build_venue_poll_keyboard(meetup.id, venues)
        await update.message.reply_text(venue_poll_text, reply_markup=venue_keyboard, parse_mode="HTML")

    await update_meetup_status(db, meetup.id, "voting")
    logger.info("Polls opened for meetup %d in group %d", meetup.id, update.effective_chat.id)


# ---------------------------------------------------------------------------
# /confirm ConversationHandler
# ---------------------------------------------------------------------------

async def confirm_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    meetup = await _require_organiser(update, context)
    if not meetup:
        return ConversationHandler.END

    if meetup.status not in ("drafting", "voting"):
        await update.message.reply_text(
            f"Cannot confirm — meetup is in '{meetup.status}' status."
        )
        return ConversationHandler.END

    db = get_db(context)
    options = await get_date_options(db, meetup.id)

    if not options:
        await update.message.reply_text(
            "❌ No date options yet. Use /suggestdate to add some first."
        )
        return ConversationHandler.END

    venues = await get_venues(db, meetup.id)
    votes_by_option = await get_date_votes(db, meetup.id)
    votes_by_venue = await get_venue_votes(db, meetup.id)

    # Store state for subsequent steps
    context.user_data["confirm_meetup_id"] = meetup.id

    results_text = format_confirm_results(meetup, options, venues, votes_by_option, votes_by_venue)
    await update.message.reply_text(results_text, parse_mode="HTML")
    return CONFIRM_CHOICE


async def confirm_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip().lower()
    meetup_id = context.user_data.get("confirm_meetup_id")

    if not meetup_id:
        await update.message.reply_text("Session expired. Please try /confirm again.")
        return ConversationHandler.END

    db = get_db(context)
    meetup = await get_meetup_by_id(db, meetup_id)
    if not meetup:
        await update.message.reply_text("Meetup not found.")
        return ConversationHandler.END

    if text == "yes":
        # Use top-voted results
        options = await get_date_options(db, meetup.id)
        venues = await get_venues(db, meetup.id)
        votes_by_option = await get_date_votes(db, meetup.id)
        votes_by_venue = await get_venue_votes(db, meetup.id)

        # Pick top date
        best_date = max(options, key=lambda o: len(votes_by_option.get(o.id, [])))

        # Pick top venue (if multiple), or single venue, or None
        best_venue = None
        if len(venues) == 1:
            best_venue = venues[0]
        elif len(venues) > 1:
            best_venue = max(venues, key=lambda v: len(votes_by_venue.get(v.id, [])))

        return await _do_confirm(update, context, meetup, best_date.datetime_iso, best_venue.id if best_venue else None)

    elif text == "pick":
        db = get_db(context)
        options = await get_date_options(db, meetup_id)
        lines = ["<b>Choose a date (reply with the number):</b>", ""]
        for i, opt in enumerate(options, 1):
            votes = await get_date_votes(db, meetup_id)
            count = len(votes.get(opt.id, []))
            lines.append(f"{i}. {_esc(opt.label)} — {count} vote(s)")
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")
        return DATE_CHOICE

    else:
        await update.message.reply_text("Please reply <b>yes</b> or <b>pick</b>.", parse_mode="HTML")
        return CONFIRM_CHOICE


async def date_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    meetup_id = context.user_data.get("confirm_meetup_id")

    db = get_db(context)
    options = await get_date_options(db, meetup_id)

    try:
        idx = int(text) - 1
        chosen = options[idx]
    except (ValueError, IndexError):
        await update.message.reply_text(
            f"Please enter a number between 1 and {len(options)}."
        )
        return DATE_CHOICE

    context.user_data["chosen_date_iso"] = chosen.datetime_iso

    meetup = await get_meetup_by_id(db, meetup_id)
    venues = await get_venues(db, meetup_id)

    if len(venues) <= 1:
        venue_id = venues[0].id if len(venues) == 1 else None
        return await _do_confirm(update, context, meetup, chosen.datetime_iso, venue_id)

    # Multiple venues — ask to pick
    votes_by_venue = await get_venue_votes(db, meetup_id)
    lines = ["<b>Choose a venue (reply with the number):</b>", ""]
    for i, v in enumerate(venues, 1):
        count = len(votes_by_venue.get(v.id, []))
        desc = f" — {_esc(v.description)}" if v.description else ""
        lines.append(f"{i}. {_esc(v.name)}{desc} ({count} vote(s))")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")
    return VENUE_CHOICE


async def venue_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    meetup_id = context.user_data.get("confirm_meetup_id")
    date_iso = context.user_data.get("chosen_date_iso")

    db = get_db(context)
    venues = await get_venues(db, meetup_id)
    meetup = await get_meetup_by_id(db, meetup_id)

    try:
        idx = int(text) - 1
        chosen_venue = venues[idx]
    except (ValueError, IndexError):
        await update.message.reply_text(
            f"Please enter a number between 1 and {len(venues)}."
        )
        return VENUE_CHOICE

    return await _do_confirm(update, context, meetup, date_iso, chosen_venue.id)


async def _do_confirm(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    meetup,
    confirmed_date_iso: str,
    confirmed_venue_id: Optional[int],
) -> int:
    """Finalises the meetup: updates DB, sends+pins card, schedules reminders."""
    # Clear conversation state
    context.user_data.pop("confirm_meetup_id", None)
    context.user_data.pop("chosen_date_iso", None)

    db = get_db(context)
    await update_meetup_confirmed(db, meetup.id, confirmed_date_iso, confirmed_venue_id)

    venue = await get_venue_by_id(db, confirmed_venue_id) if confirmed_venue_id else None
    rsvps = await get_rsvps(db, meetup.id)
    updated_meetup = await get_meetup_by_id(db, meetup.id)

    card_text = format_confirmation_card(updated_meetup, venue, rsvps)
    rsvp_keyboard = build_rsvp_keyboard(meetup.id)

    chat_id = update.effective_chat.id
    sent = await context.bot.send_message(
        chat_id, card_text, reply_markup=rsvp_keyboard, parse_mode="HTML"
    )

    # Try to pin the confirmation card
    try:
        await context.bot.pin_chat_message(chat_id, sent.message_id, disable_notification=True)
        context.chat_data["pinned_message_id"] = sent.message_id
    except (telegram.error.BadRequest, telegram.error.Forbidden) as e:
        logger.warning("Could not pin message in chat %d: %s", chat_id, e)
        await context.bot.send_message(
            chat_id,
            "⚠️ I need admin rights to pin messages. Please pin the confirmation card manually.",
        )

    # Schedule reminder jobs
    await schedule_reminders(context.application, meetup.id, confirmed_date_iso)

    logger.info(
        "Meetup %d confirmed: date=%s venue_id=%s", meetup.id, confirmed_date_iso, confirmed_venue_id
    )
    return ConversationHandler.END


async def cancel_confirm_conv(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Cancels the /confirm conversation flow (not the meetup itself)."""
    context.user_data.pop("confirm_meetup_id", None)
    context.user_data.pop("chosen_date_iso", None)
    await update.message.reply_text("Confirmation cancelled. The meetup is still active.")
    return ConversationHandler.END


confirm_conv = ConversationHandler(
    entry_points=[CommandHandler("confirm", confirm_start)],
    states={
        CONFIRM_CHOICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, confirm_choice)],
        DATE_CHOICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, date_choice)],
        VENUE_CHOICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, venue_choice)],
    },
    fallbacks=[
        CommandHandler("cancel", cancel_confirm_conv),
        MessageHandler(filters.COMMAND, cancel_confirm_conv),
    ],
    per_chat=True,
    per_user=True,
    conversation_timeout=120,
)


# ---------------------------------------------------------------------------
# /cancel meetup command
# ---------------------------------------------------------------------------

async def cancel_meetup_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    meetup = await _require_organiser(update, context)
    if not meetup:
        return

    if meetup.status == "cancelled":
        await update.message.reply_text("This meetup is already cancelled.")
        return

    # Store pending cancel in chat_data; ask for confirmation
    context.chat_data["pending_cancel_meetup_id"] = meetup.id
    await update.message.reply_text(
        f"⚠️ Are you sure you want to cancel <b>{_esc(meetup.title)}</b>?\n\n"
        "Reply /confirmcancel to proceed, or /cancelcancel to abort.",
        parse_mode="HTML",
    )


async def confirmcancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_group(update):
        return

    meetup_id = context.chat_data.pop("pending_cancel_meetup_id", None)
    if not meetup_id:
        await update.message.reply_text("Nothing to cancel.")
        return

    if update.effective_user.id != (await get_meetup_by_id(get_db(context), meetup_id)).organiser_id:
        await update.message.reply_text("Only the organiser can cancel the meetup.")
        return

    db = get_db(context)
    meetup = await get_meetup_by_id(db, meetup_id)
    if not meetup:
        return

    await update_meetup_status(db, meetup_id, "cancelled")

    # Unpin confirmation card if it exists
    pinned_id = context.chat_data.pop("pinned_message_id", None)
    if pinned_id:
        try:
            await context.bot.unpin_chat_message(update.effective_chat.id, pinned_id)
        except Exception as e:
            logger.warning("Could not unpin message: %s", e)

    # Cancel any scheduled reminder jobs
    cancel_meetup_jobs(meetup_id)

    await update.message.reply_text(
        f"❌ <b>{_esc(meetup.title)}</b> has been cancelled.",
        parse_mode="HTML",
    )
    logger.info("Meetup %d cancelled by %s", meetup_id, update.effective_user.full_name)


async def cancelcancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.chat_data.pop("pending_cancel_meetup_id", None)
    await update.message.reply_text("Cancellation aborted. The meetup is still on!")


# ---------------------------------------------------------------------------
# /nudge command
# ---------------------------------------------------------------------------

async def nudge(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    meetup = await _require_organiser(update, context)
    if not meetup:
        return

    if meetup.status not in ("drafting", "voting"):
        await update.message.reply_text(
            "Nudge is only available while the meetup is in drafting or voting stage."
        )
        return

    db = get_db(context)
    from datetime import datetime, timedelta
    import pytz, os
    tz = pytz.timezone(os.getenv("TIMEZONE", "Asia/Singapore"))
    now = datetime.now(tz)

    last_nudge_iso = await get_last_nudge(db, meetup.id)
    nudge_interval = int(os.getenv("NUDGE_INTERVAL_HOURS", "24"))
    if last_nudge_iso:
        last_dt = datetime.fromisoformat(last_nudge_iso)
        if last_dt.tzinfo is None:
            last_dt = tz.localize(last_dt)
        elapsed_hours = (now - last_dt).total_seconds() / 3600
        if elapsed_hours < nudge_interval:
            remaining = nudge_interval - elapsed_hours
            await update.message.reply_text(
                f"⏳ Please wait {remaining:.0f} more hour(s) before nudging again."
            )
            return

    msg = (
        f"👋 <b>Reminder: vote for {_esc(meetup.title)}!</b>\n\n"
        "Use the polls above to cast your vote, or /status to see the current standings."
    )
    await context.bot.send_message(update.effective_chat.id, msg, parse_mode="HTML")
    await log_nudge(db, meetup.id)
    logger.info("Manual nudge sent for meetup %d by %s", meetup.id, update.effective_user.full_name)
