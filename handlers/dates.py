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
    remaining = MAX_DATE_OPTIONS - count
    await update.message.reply_text(
        f"📅 Enter one or more dates (comma-separated, up to {remaining} more):\n\n"
        "<b>Examples:</b>\n"
        "<code>16 April 7pm</code>\n"
        "<code>16 April 7pm, 17 April 7pm, 23 April 7pm</code>\n"
        "<code>next Saturday 8pm</code>\n"
        "<code>2026-05-24 19:00</code>",
        parse_mode="HTML",
    )
    return DATE_INPUT


async def receive_date_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    raw = update.message.text.strip()

    db = get_db(context)
    meetup_id = context.user_data.pop("suggesting_date_for", None)
    if not meetup_id:
        await update.message.reply_text("Something went wrong. Please try /suggestdate again.")
        return ConversationHandler.END

    meetup = await get_active_meetup(db, update.effective_chat.id)
    if not meetup or meetup.id != meetup_id:
        await update.message.reply_text("The meetup has changed. Please try /suggestdate again.")
        return ConversationHandler.END

    # Split by comma — support entering multiple dates at once
    tokens = [t.strip() for t in raw.split(",") if t.strip()]

    added = []
    failed = []
    skipped_past = []

    for token in tokens:
        current_count = await count_date_options(db, meetup_id)
        if current_count >= MAX_DATE_OPTIONS:
            failed.append(f"{token} (limit reached)")
            continue

        dt = parse_date_input(token)
        if dt is None:
            failed.append(token)
            continue

        if not is_future_date(dt):
            skipped_past.append(token)
            continue

        label = format_datetime_label(dt)
        await add_date_option(db, meetup_id, label, to_iso(dt))
        added.append(label)

    # Build reply
    options = await get_date_options(db, meetup_id)
    option_lines = "\n".join(f"  {i+1}. {_esc(o.label)}" for i, o in enumerate(options))
    remaining = MAX_DATE_OPTIONS - len(options)

    lines = []
    if added:
        lines.append(f"✅ Added {len(added)} date(s):\n" + "\n".join(f"  • {_esc(l)}" for l in added))
    if skipped_past:
        lines.append("⚠️ Skipped (in the past):\n" + "\n".join(f"  • {_esc(t)}" for t in skipped_past))
    if failed:
        lines.append(
            "❌ Couldn't parse:\n" + "\n".join(f"  • {_esc(t)}" for t in failed) +
            "\n\nTry formats like: <code>16 April 7pm</code> or <code>23 Apr 7:30pm</code>"
        )

    if not added and not skipped_past:
        # Nothing worked at all — stay in conversation so user can retry
        await update.message.reply_text("\n\n".join(lines) or "❌ No valid dates found.", parse_mode="HTML")
        context.user_data["suggesting_date_for"] = meetup_id
        return DATE_INPUT

    if options:
        lines.append(f"\n<b>Current date options:</b>\n{option_lines}")
        if remaining > 0:
            lines.append(f"You can add {remaining} more with /suggestdate, or /startpoll to open voting.")
        else:
            lines.append("Maximum options reached. Use /startpoll to open voting.")

    await update.message.reply_text("\n\n".join(lines), parse_mode="HTML")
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
