import logging
import os

from dotenv import load_dotenv
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
)

load_dotenv()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
# Reduce noise from the telegram library
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("apscheduler").setLevel(logging.INFO)
logger = logging.getLogger(__name__)


async def post_init(app: Application) -> None:
    from db.database import init_db
    from services.scheduler import init_scheduler

    logger.info("Bot starting up. DB path: %s", os.getenv("DB_PATH", "/data/meetups.db"))
    await init_db(app)
    await init_scheduler(app)  # also calls reschedule_pending_reminders internally
    logger.info("Meetup bot is running.")


async def post_shutdown(app: Application) -> None:
    from db.database import close_db
    from services.scheduler import shutdown_scheduler

    await shutdown_scheduler()
    await close_db(app)
    logger.info("Bot shut down cleanly.")


def main() -> None:
    token = os.environ.get("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN environment variable is not set.")

    app = (
        Application.builder()
        .token(token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    # --- Import handlers ---
    from handlers.create import create_conv
    from handlers.dates import confirmreset, cancelreset, editdates, suggestdate_conv
    from handlers.general import help_command, history, status
    from handlers.organiser import (
        cancel_meetup_cmd,
        cancelcancel,
        confirm_conv,
        confirmcancel,
        nudge,
        startpoll,
    )
    from handlers.rsvp import handle_rsvp
    from handlers.venues import venue_conv
    from handlers.voting import handle_vote_date, handle_vote_venue

    # --- Register ConversationHandlers first ---
    # (PTB checks handlers in registration order; ConvHandlers must come before
    #  plain CommandHandlers that share the same entry commands)
    app.add_handler(create_conv)
    app.add_handler(suggestdate_conv)
    app.add_handler(venue_conv)
    app.add_handler(confirm_conv)

    # --- Plain command handlers ---
    app.add_handler(CommandHandler("startpoll", startpoll))
    app.add_handler(CommandHandler("editdates", editdates))
    app.add_handler(CommandHandler("confirmreset", confirmreset))
    app.add_handler(CommandHandler("cancelreset", cancelreset))
    app.add_handler(CommandHandler("cancel", cancel_meetup_cmd))
    app.add_handler(CommandHandler("confirmcancel", confirmcancel))
    app.add_handler(CommandHandler("cancelcancel", cancelcancel))
    app.add_handler(CommandHandler("nudge", nudge))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("history", history))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("start", help_command))

    # --- Inline button callback handlers ---
    app.add_handler(CallbackQueryHandler(handle_vote_date, pattern=r"^vote_date:"))
    app.add_handler(CallbackQueryHandler(handle_vote_venue, pattern=r"^vote_venue:"))
    app.add_handler(CallbackQueryHandler(handle_rsvp, pattern=r"^rsvp:"))

    logger.info("All handlers registered. Starting polling...")
    app.run_polling(
        allowed_updates=["message", "callback_query"],
        drop_pending_updates=True,
    )


if __name__ == "__main__":
    main()
