import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import aiosqlite
import pytz

from db.models import DateOption, Meetup, RSVP, Venue, VenueVote

logger = logging.getLogger(__name__)

DB_PATH = os.getenv("DB_PATH", "/data/meetups.db")
TIMEZONE = os.getenv("TIMEZONE", "Asia/Singapore")


def _now_iso() -> str:
    tz = pytz.timezone(TIMEZONE)
    return datetime.now(tz).isoformat()


def _row_to_meetup(row) -> Meetup:
    return Meetup(
        id=row["id"],
        group_id=row["group_id"],
        title=row["title"],
        description=row["description"],
        organiser_id=row["organiser_id"],
        organiser_name=row["organiser_name"],
        status=row["status"],
        confirmed_date=row["confirmed_date"],
        confirmed_venue_id=row["confirmed_venue_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_date_option(row) -> DateOption:
    return DateOption(
        id=row["id"],
        meetup_id=row["meetup_id"],
        label=row["label"],
        datetime_iso=row["datetime_iso"],
    )


def _row_to_venue(row) -> Venue:
    return Venue(
        id=row["id"],
        meetup_id=row["meetup_id"],
        name=row["name"],
        description=row["description"],
        link=row["link"],
    )


# ---------------------------------------------------------------------------
# Connection lifecycle
# ---------------------------------------------------------------------------

async def init_db(app) -> None:
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = await aiosqlite.connect(DB_PATH)
    conn.row_factory = aiosqlite.Row
    await conn.execute("PRAGMA journal_mode=WAL")
    await conn.execute("PRAGMA foreign_keys=ON")
    app.bot_data["db"] = conn
    await _create_schema(conn)
    logger.info("Database initialised at %s", DB_PATH)


async def close_db(app) -> None:
    conn: aiosqlite.Connection = app.bot_data.get("db")
    if conn:
        await conn.close()
        logger.info("Database connection closed")


def get_db(context) -> aiosqlite.Connection:
    return context.bot_data["db"]


async def _create_schema(conn: aiosqlite.Connection) -> None:
    await conn.executescript("""
        CREATE TABLE IF NOT EXISTS meetups (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id            INTEGER NOT NULL,
            title               TEXT    NOT NULL,
            description         TEXT,
            organiser_id        INTEGER NOT NULL,
            organiser_name      TEXT    NOT NULL,
            status              TEXT    NOT NULL DEFAULT 'drafting',
            confirmed_date      TEXT,
            confirmed_venue_id  INTEGER,
            created_at          TEXT    NOT NULL,
            updated_at          TEXT    NOT NULL
        );

        CREATE TABLE IF NOT EXISTS date_options (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            meetup_id    INTEGER NOT NULL REFERENCES meetups(id),
            label        TEXT    NOT NULL,
            datetime_iso TEXT    NOT NULL
        );

        CREATE TABLE IF NOT EXISTS date_votes (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            meetup_id      INTEGER NOT NULL REFERENCES meetups(id),
            date_option_id INTEGER NOT NULL REFERENCES date_options(id),
            user_id        INTEGER NOT NULL,
            user_name      TEXT    NOT NULL,
            UNIQUE(date_option_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS venues (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            meetup_id   INTEGER NOT NULL REFERENCES meetups(id),
            name        TEXT    NOT NULL,
            description TEXT,
            link        TEXT
        );

        CREATE TABLE IF NOT EXISTS venue_votes (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            meetup_id INTEGER NOT NULL REFERENCES meetups(id),
            venue_id  INTEGER NOT NULL REFERENCES venues(id),
            user_id   INTEGER NOT NULL,
            user_name TEXT    NOT NULL,
            UNIQUE(meetup_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS rsvps (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            meetup_id  INTEGER NOT NULL REFERENCES meetups(id),
            user_id    INTEGER NOT NULL,
            user_name  TEXT    NOT NULL,
            status     TEXT    NOT NULL,
            updated_at TEXT    NOT NULL,
            UNIQUE(meetup_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS nudge_log (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            meetup_id  INTEGER NOT NULL REFERENCES meetups(id),
            sent_at    TEXT    NOT NULL
        );
    """)
    await conn.commit()


# ---------------------------------------------------------------------------
# Meetup CRUD
# ---------------------------------------------------------------------------

async def create_meetup(
    conn: aiosqlite.Connection,
    group_id: int,
    title: str,
    description: Optional[str],
    organiser_id: int,
    organiser_name: str,
) -> int:
    now = _now_iso()
    cursor = await conn.execute(
        """INSERT INTO meetups (group_id, title, description, organiser_id, organiser_name,
                                status, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, 'drafting', ?, ?)""",
        (group_id, title, description, organiser_id, organiser_name, now, now),
    )
    await conn.commit()
    return cursor.lastrowid


async def get_active_meetup(conn: aiosqlite.Connection, group_id: int) -> Optional[Meetup]:
    """Returns the most recent non-cancelled meetup for the group."""
    async with conn.execute(
        """SELECT * FROM meetups
           WHERE group_id = ? AND status NOT IN ('cancelled')
           ORDER BY created_at DESC LIMIT 1""",
        (group_id,),
    ) as cur:
        row = await cur.fetchone()
    return _row_to_meetup(row) if row else None


async def get_meetup_by_id(conn: aiosqlite.Connection, meetup_id: int) -> Optional[Meetup]:
    async with conn.execute("SELECT * FROM meetups WHERE id = ?", (meetup_id,)) as cur:
        row = await cur.fetchone()
    return _row_to_meetup(row) if row else None


async def update_meetup_status(conn: aiosqlite.Connection, meetup_id: int, status: str) -> None:
    await conn.execute(
        "UPDATE meetups SET status = ?, updated_at = ? WHERE id = ?",
        (status, _now_iso(), meetup_id),
    )
    await conn.commit()


async def update_meetup_confirmed(
    conn: aiosqlite.Connection,
    meetup_id: int,
    confirmed_date: str,
    confirmed_venue_id: Optional[int],
) -> None:
    await conn.execute(
        """UPDATE meetups
           SET status = 'confirmed', confirmed_date = ?, confirmed_venue_id = ?, updated_at = ?
           WHERE id = ?""",
        (confirmed_date, confirmed_venue_id, _now_iso(), meetup_id),
    )
    await conn.commit()


async def cancel_meetup(conn: aiosqlite.Connection, meetup_id: int) -> None:
    await update_meetup_status(conn, meetup_id, "cancelled")


async def get_recent_meetups(
    conn: aiosqlite.Connection, group_id: int, limit: int = 5
) -> list[Meetup]:
    async with conn.execute(
        "SELECT * FROM meetups WHERE group_id = ? ORDER BY created_at DESC LIMIT ?",
        (group_id, limit),
    ) as cur:
        rows = await cur.fetchall()
    return [_row_to_meetup(r) for r in rows]


async def get_all_active_meetups(conn: aiosqlite.Connection) -> list[Meetup]:
    """Returns all meetups in drafting or voting status across all groups."""
    async with conn.execute(
        "SELECT * FROM meetups WHERE status IN ('drafting', 'voting')"
    ) as cur:
        rows = await cur.fetchall()
    return [_row_to_meetup(r) for r in rows]


async def get_confirmed_meetups(conn: aiosqlite.Connection) -> list[Meetup]:
    """Returns all confirmed meetups (used for rescheduling reminders on restart)."""
    async with conn.execute(
        "SELECT * FROM meetups WHERE status = 'confirmed'"
    ) as cur:
        rows = await cur.fetchall()
    return [_row_to_meetup(r) for r in rows]


# ---------------------------------------------------------------------------
# Date options
# ---------------------------------------------------------------------------

async def add_date_option(
    conn: aiosqlite.Connection,
    meetup_id: int,
    label: str,
    datetime_iso: str,
) -> int:
    cursor = await conn.execute(
        "INSERT INTO date_options (meetup_id, label, datetime_iso) VALUES (?, ?, ?)",
        (meetup_id, label, datetime_iso),
    )
    await conn.commit()
    return cursor.lastrowid


async def get_date_options(conn: aiosqlite.Connection, meetup_id: int) -> list[DateOption]:
    async with conn.execute(
        "SELECT * FROM date_options WHERE meetup_id = ? ORDER BY datetime_iso",
        (meetup_id,),
    ) as cur:
        rows = await cur.fetchall()
    return [_row_to_date_option(r) for r in rows]


async def count_date_options(conn: aiosqlite.Connection, meetup_id: int) -> int:
    async with conn.execute(
        "SELECT COUNT(*) FROM date_options WHERE meetup_id = ?", (meetup_id,)
    ) as cur:
        row = await cur.fetchone()
    return row[0]


async def delete_date_options(conn: aiosqlite.Connection, meetup_id: int) -> None:
    """Deletes all date options (and their votes) for a meetup."""
    await conn.execute(
        "DELETE FROM date_votes WHERE meetup_id = ?", (meetup_id,)
    )
    await conn.execute(
        "DELETE FROM date_options WHERE meetup_id = ?", (meetup_id,)
    )
    await conn.commit()


# ---------------------------------------------------------------------------
# Date votes — multi-select toggle
# ---------------------------------------------------------------------------

async def toggle_date_vote(
    conn: aiosqlite.Connection,
    meetup_id: int,
    date_option_id: int,
    user_id: int,
    user_name: str,
) -> bool:
    """Toggle a vote. Returns True if vote was added, False if removed."""
    await conn.execute("SAVEPOINT vote_toggle")
    try:
        cursor = await conn.execute(
            """INSERT OR IGNORE INTO date_votes (meetup_id, date_option_id, user_id, user_name)
               VALUES (?, ?, ?, ?)""",
            (meetup_id, date_option_id, user_id, user_name),
        )
        if cursor.rowcount == 0:
            # Row already existed — toggle off
            await conn.execute(
                "DELETE FROM date_votes WHERE date_option_id = ? AND user_id = ?",
                (date_option_id, user_id),
            )
            await conn.execute("RELEASE SAVEPOINT vote_toggle")
            await conn.commit()
            return False
        await conn.execute("RELEASE SAVEPOINT vote_toggle")
        await conn.commit()
        return True
    except Exception:
        await conn.execute("ROLLBACK TO SAVEPOINT vote_toggle")
        raise


async def get_date_votes(conn: aiosqlite.Connection, meetup_id: int) -> dict[int, list[str]]:
    """Returns {date_option_id: [user_name, ...]}"""
    async with conn.execute(
        "SELECT date_option_id, user_name FROM date_votes WHERE meetup_id = ?",
        (meetup_id,),
    ) as cur:
        rows = await cur.fetchall()
    result: dict[int, list[str]] = {}
    for row in rows:
        oid = row["date_option_id"]
        result.setdefault(oid, []).append(row["user_name"])
    return result


async def get_user_date_votes(
    conn: aiosqlite.Connection, meetup_id: int, user_id: int
) -> list[int]:
    """Returns list of date_option_ids the user has voted for."""
    async with conn.execute(
        "SELECT date_option_id FROM date_votes WHERE meetup_id = ? AND user_id = ?",
        (meetup_id, user_id),
    ) as cur:
        rows = await cur.fetchall()
    return [r["date_option_id"] for r in rows]


# ---------------------------------------------------------------------------
# Venues
# ---------------------------------------------------------------------------

async def add_venue(
    conn: aiosqlite.Connection,
    meetup_id: int,
    name: str,
    description: Optional[str],
    link: Optional[str],
) -> int:
    cursor = await conn.execute(
        "INSERT INTO venues (meetup_id, name, description, link) VALUES (?, ?, ?, ?)",
        (meetup_id, name, description, link),
    )
    await conn.commit()
    return cursor.lastrowid


async def get_venues(conn: aiosqlite.Connection, meetup_id: int) -> list[Venue]:
    async with conn.execute(
        "SELECT * FROM venues WHERE meetup_id = ? ORDER BY id", (meetup_id,)
    ) as cur:
        rows = await cur.fetchall()
    return [_row_to_venue(r) for r in rows]


async def count_venues(conn: aiosqlite.Connection, meetup_id: int) -> int:
    async with conn.execute(
        "SELECT COUNT(*) FROM venues WHERE meetup_id = ?", (meetup_id,)
    ) as cur:
        row = await cur.fetchone()
    return row[0]


async def get_venue_by_id(conn: aiosqlite.Connection, venue_id: int) -> Optional[Venue]:
    async with conn.execute("SELECT * FROM venues WHERE id = ?", (venue_id,)) as cur:
        row = await cur.fetchone()
    return _row_to_venue(row) if row else None


# ---------------------------------------------------------------------------
# Venue votes — radio (one per user per meetup)
# ---------------------------------------------------------------------------

async def set_venue_vote(
    conn: aiosqlite.Connection,
    meetup_id: int,
    venue_id: int,
    user_id: int,
    user_name: str,
) -> None:
    """Delete any existing venue vote for this user, then insert new one."""
    await conn.execute(
        "DELETE FROM venue_votes WHERE meetup_id = ? AND user_id = ?",
        (meetup_id, user_id),
    )
    await conn.execute(
        "INSERT INTO venue_votes (meetup_id, venue_id, user_id, user_name) VALUES (?, ?, ?, ?)",
        (meetup_id, venue_id, user_id, user_name),
    )
    await conn.commit()


async def get_venue_votes(conn: aiosqlite.Connection, meetup_id: int) -> dict[int, list[str]]:
    """Returns {venue_id: [user_name, ...]}"""
    async with conn.execute(
        "SELECT venue_id, user_name FROM venue_votes WHERE meetup_id = ?", (meetup_id,)
    ) as cur:
        rows = await cur.fetchall()
    result: dict[int, list[str]] = {}
    for row in rows:
        result.setdefault(row["venue_id"], []).append(row["user_name"])
    return result


async def get_user_venue_vote(
    conn: aiosqlite.Connection, meetup_id: int, user_id: int
) -> Optional[int]:
    """Returns the venue_id the user voted for, or None."""
    async with conn.execute(
        "SELECT venue_id FROM venue_votes WHERE meetup_id = ? AND user_id = ?",
        (meetup_id, user_id),
    ) as cur:
        row = await cur.fetchone()
    return row["venue_id"] if row else None


# ---------------------------------------------------------------------------
# RSVPs
# ---------------------------------------------------------------------------

async def upsert_rsvp(
    conn: aiosqlite.Connection,
    meetup_id: int,
    user_id: int,
    user_name: str,
    status: str,
) -> None:
    now = _now_iso()
    await conn.execute(
        """INSERT INTO rsvps (meetup_id, user_id, user_name, status, updated_at)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(meetup_id, user_id) DO UPDATE SET
               status = excluded.status,
               user_name = excluded.user_name,
               updated_at = excluded.updated_at""",
        (meetup_id, user_id, user_name, status, now),
    )
    await conn.commit()


async def get_rsvps(
    conn: aiosqlite.Connection, meetup_id: int
) -> dict[str, list[str]]:
    """Returns {"going": [...], "not_going": [...], "maybe": [...]}"""
    async with conn.execute(
        "SELECT user_name, status FROM rsvps WHERE meetup_id = ?", (meetup_id,)
    ) as cur:
        rows = await cur.fetchall()
    result: dict[str, list[str]] = {"going": [], "not_going": [], "maybe": []}
    for row in rows:
        result.setdefault(row["status"], []).append(row["user_name"])
    return result


async def is_rsvp_locked(conn: aiosqlite.Connection, meetup_id: int) -> bool:
    """Returns True if meetup starts within 1 hour (time-based lock, no flag)."""
    meetup = await get_meetup_by_id(conn, meetup_id)
    if not meetup or not meetup.confirmed_date:
        return False
    tz = pytz.timezone(TIMEZONE)
    meetup_dt = datetime.fromisoformat(meetup.confirmed_date)
    if meetup_dt.tzinfo is None:
        meetup_dt = tz.localize(meetup_dt)
    now = datetime.now(tz)
    return now >= meetup_dt - timedelta(hours=1)


# ---------------------------------------------------------------------------
# Nudge log
# ---------------------------------------------------------------------------

async def log_nudge(conn: aiosqlite.Connection, meetup_id: int) -> None:
    await conn.execute(
        "INSERT INTO nudge_log (meetup_id, sent_at) VALUES (?, ?)",
        (meetup_id, _now_iso()),
    )
    await conn.commit()


async def get_last_nudge(conn: aiosqlite.Connection, meetup_id: int) -> Optional[str]:
    """Returns the ISO timestamp of the last nudge, or None."""
    async with conn.execute(
        "SELECT sent_at FROM nudge_log WHERE meetup_id = ? ORDER BY sent_at DESC LIMIT 1",
        (meetup_id,),
    ) as cur:
        row = await cur.fetchone()
    return row["sent_at"] if row else None
