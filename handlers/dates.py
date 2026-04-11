import logging

from telegram import Update
from telegram.ext import (
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from db.database import (
    add_date_option,
    count_date_options,
    delete_date_options,
    get_active_meetup,
    get_date_options,
    get_db,
)
from utils.validators import format_datetime_label, is_future_date, parse_date_input, to_iso

logger = logging.getLogger(__name__)

DATE_INPUT = 0
MAX_DATE_OPTIONS = 5


def _is_group(update: Update) -> bool:
    return update.effective_chat.type in ("group", "supergroup")


def _esc(text: str) -> str:
    if not text:
        return ""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ---------------------------------------------------------------------------
# /suggestdate ConversationHandler
# ---------------------------------------------------------------------------

async def suggestdate_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_group(update):
        await update.message.reply_text("Please use this bot in a group chat.")
        return ConversationHandler.END

    db = get_db(context)
    meetup = await get_active_meetup(db, update.effective_chat.id)

    if not meetup:
        await update.message.reply_text("No active meetup. Use /newmeetup to create one.")
        return ConversationHandler.END

    if meetup.status in ("confirmed", "cancelled"):
        await update.message.reply_text(
            f"The meetup is already {meetup.status}. No more date suggestions."
        )
        return ConversationHandler.END

    count = await count_date_options(db, meetup.id)
    if count >= MAX_DATE_OPTIONS:
        await update.message.reply_text(
            f"Maximum {MAX_DATE_OPTIONS} date options reached. Use /startpoll to open voting."
        )
        return ConversationHandler.END

    context.user_data["suggesting_date_for"] = meetup.id
    await update.message.reply_text(
        "📅 Enter a date and time:\n"
        "Examples: <code>24 May 7pm</code>, <code>next Saturday 8pm</code>, <code>2026-06-14 19:00</code>",
        parse_mode="HTML",
    )
    return DATE_INPUT


async def receive_date_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    dt = parse_date_input(text)

    if dt is None:
        await update.message.reply_text(
            "❌ Couldn't parse that date. Try something like:\n"
            "<code>14 Jun 7pm</code> or <code>next Saturday 7:30pm</code>",
            parse_mode="HTML",
        )
        return DATE_INPUT

    if not is_future_date(dt):
        await update.message.reply_text(
            "❌ That date is in the past. Please pick a future date."
        )
        return DATE_INPUT

    db = get_db(context)
    meetup_id = context.user_data.pop("suggesting_date_for", None)
    if not meetup_id:
        await update.message.reply_text("Something went wrong. Please try /suggestdate again.")
        return ConversationHandler.END

    # Double-check the meetup is still active
    meetup = await get_active_meetup(db, update.effective_chat.id)
    if not meetup or meetup.id != meetup_id:
        await update.message.reply_text("The meetup has changed. Please try /suggestdate again.")
        return ConversationHandler.END

    count = await count_date_options(db, meetup_id)
    if count >= MAX_DATE_OPTIONS:
        await update.message.reply_text(
            f"Maximum {MAX_DATE_OPTIONS} date options already reached."
        )
        return ConversationHandler.END

    label = format_datetime_label(dt)
    await add_date_option(db, meetup_id, label, to_iso(dt))

    # Show all current options
    options = await get_date_options(db, meetup_id)
    option_lines = "\n".join(f"  {i+1}. {_esc(o.label)}" for i, o in enumerate(options))
    remaining = MAX_DATE_OPTIONS - len(options)

    await update.message.reply_text(
        f"✅ Added: <b>{_esc(label)}</b>\n\n"
        f"<b>Current date options:</b>\n{option_lines}\n\n"
        f"You can add {remaining} more. Use /suggestdate again, or /startpoll to open voting.",
        parse_mode="HTML",
    )
    return ConversationHandler.END


async def cancel_suggestdate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("suggesting_date_for", None)
    await update.message.reply_text("Date suggestion cancelled.")
    return ConversationHandler.END


suggestdate_conv = ConversationHandler(
    entry_points=[CommandHandler("suggestdate", suggestdate_start)],
    states={
        DATE_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_date_input)],
    },
    fallbacks=[
        CommandHandler("cancel", cancel_suggestdate),
        MessageHandler(filters.COMMAND, cancel_suggestdate),
    ],
    per_chat=True,
    per_user=True,
    conversation_timeout=300,
)


# ---------------------------------------------------------------------------
# /editdates — plain command handler (organiser only, no ConversationHandler needed)
# ---------------------------------------------------------------------------

async def editdates(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_group(update):
        await update.message.reply_text("Please use this bot in a group chat.")
        return

    db = get_db(context)
    meetup = await get_active_meetup(db, update.effective_chat.id)

    if not meetup:
        await update.message.reply_text("No active meetup.")
        return

    if meetup.status not in ("drafting", "voting"):
        await update.message.reply_text("Date editing is only available during drafting or voting.")
        return

    if update.effective_user.id != meetup.organiser_id:
        await update.message.reply_text(
            f"⛔ Only {_esc(meetup.organiser_name)} (the organiser) can edit dates."
        )
        return

    # Store pending reset in chat_data so /confirmreset can pick it up
    context.chat_data["pending_reset"] = "dates"
    context.chat_data["pending_reset_meetup_id"] = meetup.id

    await update.message.reply_text(
        "⚠️ This will delete all current date options and votes.\n\n"
        "Reply /confirmreset to proceed, or /cancelreset to abort."
    )


async def confirmreset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_group(update):
        return

    if context.chat_data.get("pending_reset") != "dates":
        await update.message.reply_text("Nothing to reset.")
        return

    meetup_id = context.chat_data.pop("pending_reset_meetup_id", None)
    context.chat_data.pop("pending_reset", None)

    if not meetup_id:
        await update.message.reply_text("Reset failed — meetup not found.")
        return

    db = get_db(context)
    meetup = await get_active_meetup(db, update.effective_chat.id)

    if not meetup or meetup.id != meetup_id:
        await update.message.reply_text("The meetup has changed. Please try /editdates again.")
        return

    if update.effective_user.id != meetup.organiser_id:
        await update.message.reply_text("Only the organiser can reset dates.")
        return

    await delete_date_options(db, meetup_id)

    await update.message.reply_text(
        "🔄 All date options and votes have been cleared.\n\n"
        "Use /suggestdate to add new options, then /startpoll when ready."
    )
    logger.info("Date options reset for meetup %d by %s", meetup_id, update.effective_user.full_name)


async def cancelreset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.chat_data.pop("pending_reset", None)
    context.chat_data.pop("pending_reset_meetup_id", None)
    await update.message.reply_text("Reset cancelled.")
