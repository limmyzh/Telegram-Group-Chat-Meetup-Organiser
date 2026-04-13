import logging

from telegram import Update
from telegram.ext import (
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from db.database import create_meetup, get_active_meetup, cancel_meetup, get_db

logger = logging.getLogger(__name__)

TITLE, DESCRIPTION = range(2)


def _is_group(update: Update) -> bool:
    return update.effective_chat.type in ("group", "supergroup")


async def newmeetup_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_group(update):
        await update.message.reply_text("Please use this bot in a group chat.")
        return ConversationHandler.END

    db = get_db(context)
    group_id = update.effective_chat.id
    existing = await get_active_meetup(db, group_id)

    if existing:
        context.user_data["replacing_meetup_id"] = existing.id
        await update.message.reply_text(
            f"⚠️ There's already an active meetup: <b>{_esc(existing.title)}</b>\n\n"
            f"Reply <b>yes</b> to replace it, or anything else to cancel.",
            parse_mode="HTML",
        )
        return TITLE  # Reuse TITLE state to capture the yes/no response

    context.user_data.pop("replacing_meetup_id", None)
    await update.message.reply_text(
        "🎉 Let's create a new meetup!\n\nWhat should we call it? (e.g. CNY Dinner, Boba Run)"
    )
    return TITLE


async def receive_title(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()

    # Handle the replace-existing flow
    if "replacing_meetup_id" in context.user_data:
        if text.lower() != "yes":
            context.user_data.clear()
            await update.message.reply_text("Okay, keeping the existing meetup.")
            return ConversationHandler.END
        # Cancel the existing meetup and continue to create a new one
        db = get_db(context)
        await cancel_meetup(db, context.user_data.pop("replacing_meetup_id"))
        await update.message.reply_text(
            "The existing meetup has been cancelled.\n\nWhat should we call the new meetup?"
        )
        return TITLE

    if not text:
        await update.message.reply_text("Please enter a title for the meetup.")
        return TITLE

    if len(text) > 100:
        await update.message.reply_text("Title is too long (max 100 characters). Try a shorter one.")
        return TITLE

    context.user_data["new_meetup_title"] = text
    await update.message.reply_text(
        f"Got it! <b>{_esc(text)}</b>\n\n"
        "Add a short description or notes? (or /skip to skip)",
        parse_mode="HTML",
    )
    return DESCRIPTION


async def skip_description(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    return await _finish_creation(update, context, description=None)


async def receive_description(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    return await _finish_creation(update, context, description=update.message.text.strip() or None)


async def _finish_creation(update: Update, context: ContextTypes.DEFAULT_TYPE, description) -> int:
    title = context.user_data.pop("new_meetup_title", None)
    context.user_data.pop("replacing_meetup_id", None)

    if not title:
        await update.message.reply_text("Something went wrong. Please try /newmeetup again.")
        return ConversationHandler.END

    db = get_db(context)
    user = update.effective_user
    group_id = update.effective_chat.id

    meetup_id = await create_meetup(
        db,
        group_id=group_id,
        title=title,
        description=description,
        organiser_id=user.id,
        organiser_name=user.full_name,
    )

    desc_line = f"\n<i>{_esc(description)}</i>" if description else ""
    await update.message.reply_text(
        f"✅ Meetup created: <b>{_esc(title)}</b>{desc_line}\n"
        f"Organiser: {_esc(user.full_name)}\n\n"
        "Next steps:\n"
        "• /suggestdate — Add date options\n"
        "• /suggestvenue — Add venue options\n"
        "• /startpoll — Open voting when ready",
        parse_mode="HTML",
    )
    logger.info("Meetup %d created by %s in group %d", meetup_id, user.full_name, group_id)
    return ConversationHandler.END


async def cancel_creation(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("new_meetup_title", None)
    context.user_data.pop("replacing_meetup_id", None)
    await update.message.reply_text("Meetup creation cancelled.")
    return ConversationHandler.END


def _esc(text: str) -> str:
    if not text:
        return ""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


create_conv = ConversationHandler(
    entry_points=[CommandHandler("newmeetup", newmeetup_start)],
    states={
        TITLE: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_title)],
        DESCRIPTION: [
            CommandHandler("skip", skip_description),
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_description),
        ],
    },
    fallbacks=[
        CommandHandler("cancel", cancel_creation),
        MessageHandler(filters.COMMAND, cancel_creation),
    ],
    per_chat=True,
    per_user=True,
    conversation_timeout=300,
)
