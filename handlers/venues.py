import logging

from telegram import Update
from telegram.ext import (
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from db.database import add_venue, count_venues, get_active_meetup, get_db, get_venues

logger = logging.getLogger(__name__)

VENUE_NAME, VENUE_DESC, VENUE_LINK = range(3)
MAX_VENUES = 4


def _is_group(update: Update) -> bool:
    return update.effective_chat.type in ("group", "supergroup")


def _esc(text: str) -> str:
    if not text:
        return ""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def suggestvenue_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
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
            f"The meetup is already {meetup.status}. No more venue suggestions."
        )
        return ConversationHandler.END

    count = await count_venues(db, meetup.id)
    if count >= MAX_VENUES:
        await update.message.reply_text(f"Maximum {MAX_VENUES} venues reached.")
        return ConversationHandler.END

    context.user_data["new_venue"] = {"meetup_id": meetup.id}
    await update.message.reply_text("📍 What's the venue name?")
    return VENUE_NAME


async def receive_venue_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    name = update.message.text.strip()
    if not name:
        await update.message.reply_text("Please enter a venue name.")
        return VENUE_NAME

    context.user_data["new_venue"]["name"] = name
    await update.message.reply_text(
        "Short description? (e.g. Hawker centre, ~$15/pax, Raffles Place)\n"
        "Or /skip to skip."
    )
    return VENUE_DESC


async def skip_venue_desc(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["new_venue"]["description"] = None
    await update.message.reply_text("Link or address? (Google Maps, website)\nOr /skip to skip.")
    return VENUE_LINK


async def receive_venue_desc(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["new_venue"]["description"] = update.message.text.strip() or None
    await update.message.reply_text("Link or address? (Google Maps, website)\nOr /skip to skip.")
    return VENUE_LINK


async def skip_venue_link(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["new_venue"]["link"] = None
    return await _finish_venue(update, context)


async def receive_venue_link(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["new_venue"]["link"] = update.message.text.strip() or None
    return await _finish_venue(update, context)


async def _finish_venue(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    venue_data = context.user_data.pop("new_venue", {})
    name = venue_data.get("name")
    description = venue_data.get("description")
    link = venue_data.get("link")
    meetup_id = venue_data.get("meetup_id")

    if not name or not meetup_id:
        await update.message.reply_text("Something went wrong. Please try /suggestvenue again.")
        return ConversationHandler.END

    db = get_db(context)
    meetup = await get_active_meetup(db, update.effective_chat.id)
    if not meetup or meetup.id != meetup_id:
        await update.message.reply_text("The meetup has changed. Please try /suggestvenue again.")
        return ConversationHandler.END

    count = await count_venues(db, meetup_id)
    if count >= MAX_VENUES:
        await update.message.reply_text(f"Maximum {MAX_VENUES} venues already reached.")
        return ConversationHandler.END

    await add_venue(db, meetup_id, name, description, link)

    desc_line = f"\n{_esc(description)}" if description else ""
    link_line = f"\n🔗 {link}" if link else ""
    venues = await get_venues(db, meetup_id)
    remaining = MAX_VENUES - len(venues)

    await update.message.reply_text(
        f"✅ Venue added:\n<b>{_esc(name)}</b>{desc_line}{link_line}\n\n"
        f"You can add {remaining} more. Use /suggestvenue again, or /startpoll to open voting.",
        parse_mode="HTML",
    )
    logger.info("Venue '%s' added to meetup %d", name, meetup_id)
    return ConversationHandler.END


async def cancel_venue(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("new_venue", None)
    await update.message.reply_text("Venue suggestion cancelled.")
    return ConversationHandler.END


venue_conv = ConversationHandler(
    entry_points=[CommandHandler("suggestvenue", suggestvenue_start)],
    states={
        VENUE_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_venue_name)],
        VENUE_DESC: [
            CommandHandler("skip", skip_venue_desc),
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_venue_desc),
        ],
        VENUE_LINK: [
            CommandHandler("skip", skip_venue_link),
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_venue_link),
        ],
    },
    fallbacks=[
        CommandHandler("cancel", cancel_venue),
        MessageHandler(filters.COMMAND, cancel_venue),
    ],
    per_chat=True,
    per_user=True,
    conversation_timeout=300,
)
