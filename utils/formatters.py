from typing import Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from db.models import DateOption, Meetup, Venue


# ---------------------------------------------------------------------------
# Poll text formatters
# ---------------------------------------------------------------------------

def format_date_poll(
    meetup: Meetup,
    date_options: list[DateOption],
    votes_by_option: dict[int, list[str]],
) -> str:
    lines = [f"<b>📅 When are you free for {_esc(meetup.title)}?</b>", ""]
    lines.append("Tap all dates that work for you:")
    lines.append("")
    for opt in date_options:
        voters = votes_by_option.get(opt.id, [])
        count = len(voters)
        voter_str = f" — {', '.join(_esc(v) for v in voters)}" if voters else ""
        lines.append(f"• <b>{_esc(opt.label)}</b> ({count} vote{'s' if count != 1 else ''}){voter_str}")
    return "\n".join(lines)


def format_venue_poll(
    meetup: Meetup,
    venues: list[Venue],
    votes_by_venue: dict[int, list[str]],
) -> str:
    lines = [f"<b>📍 Where should we meet for {_esc(meetup.title)}?</b>", ""]
    lines.append("Pick your preferred venue:")
    lines.append("")
    for v in venues:
        voters = votes_by_venue.get(v.id, [])
        count = len(voters)
        desc = f" — {_esc(v.description)}" if v.description else ""
        voter_str = f" ({count} vote{'s' if count != 1 else ''})"
        lines.append(f"• <b>{_esc(v.name)}</b>{desc}{voter_str}")
        if v.link:
            lines.append(f"  🔗 {v.link}")
    return "\n".join(lines)


def format_confirmation_card(
    meetup: Meetup,
    venue: Optional[Venue],
    rsvps: dict[str, list[str]],
) -> str:
    from utils.validators import from_iso, format_datetime_label
    lines = ["<b>✅ MEETUP CONFIRMED!</b>", ""]
    lines.append(f"<b>{_esc(meetup.title)}</b>")
    if meetup.description:
        lines.append(f"<i>{_esc(meetup.description)}</i>")
    lines.append("")
    if meetup.confirmed_date:
        dt = from_iso(meetup.confirmed_date)
        lines.append(f"📅 <b>{format_datetime_label(dt)}</b>")
    if venue:
        venue_line = f"📍 <b>{_esc(venue.name)}</b>"
        if venue.description:
            venue_line += f" — {_esc(venue.description)}"
        lines.append(venue_line)
        if venue.link:
            lines.append(f"🔗 {venue.link}")
    lines.append("")
    lines.append(f"Organised by {_esc(meetup.organiser_name)}")
    lines.append("")
    lines.append("<b>RSVPs:</b>")
    going = rsvps.get("going", [])
    not_going = rsvps.get("not_going", [])
    maybe = rsvps.get("maybe", [])
    lines.append(f"✅ Going ({len(going)}): {', '.join(_esc(n) for n in going) or '—'}")
    lines.append(f"❓ Maybe ({len(maybe)}): {', '.join(_esc(n) for n in maybe) or '—'}")
    lines.append(f"❌ Not Going ({len(not_going)}): {', '.join(_esc(n) for n in not_going) or '—'}")
    return "\n".join(lines)


def format_meetup_summary(
    meetup: Meetup,
    date_options: list[DateOption],
    venues: list[Venue],
    votes_by_option: dict[int, list[str]],
    votes_by_venue: dict[int, list[str]],
    rsvps: Optional[dict[str, list[str]]] = None,
) -> str:
    from utils.validators import from_iso, format_datetime_label

    status_label = {
        "drafting": "📝 Drafting",
        "voting": "🗳️ Voting in Progress",
        "confirmed": "✅ Confirmed",
        "cancelled": "❌ Cancelled",
    }.get(meetup.status, meetup.status)

    lines = [f"<b>{_esc(meetup.title)}</b> — {status_label}", ""]
    if meetup.description:
        lines.append(f"<i>{_esc(meetup.description)}</i>")
        lines.append("")

    if meetup.status == "confirmed" and meetup.confirmed_date:
        dt = from_iso(meetup.confirmed_date)
        lines.append(f"📅 {format_datetime_label(dt)}")

    if date_options and meetup.status in ("drafting", "voting"):
        lines.append("<b>Date options:</b>")
        for opt in date_options:
            voters = votes_by_option.get(opt.id, [])
            count = len(voters)
            voter_str = f" ({', '.join(_esc(n) for n in voters)})" if voters else " (no votes yet)"
            lines.append(f"  • {_esc(opt.label)} — {count} vote{'s' if count != 1 else ''}{voter_str}")
        lines.append("")

    if venues and meetup.status in ("drafting", "voting"):
        lines.append("<b>Venue options:</b>")
        for v in venues:
            voters = votes_by_venue.get(v.id, [])
            count = len(voters)
            voter_str = f" ({', '.join(_esc(n) for n in voters)})" if voters else " (no votes yet)"
            lines.append(f"  • {_esc(v.name)} — {count} vote{'s' if count != 1 else ''}{voter_str}")
        lines.append("")

    if rsvps and meetup.status == "confirmed":
        going = rsvps.get("going", [])
        not_going = rsvps.get("not_going", [])
        maybe = rsvps.get("maybe", [])
        lines.append("<b>RSVPs:</b>")
        lines.append(f"  ✅ Going ({len(going)}): {', '.join(_esc(n) for n in going) or '—'}")
        lines.append(f"  ❓ Maybe ({len(maybe)}): {', '.join(_esc(n) for n in maybe) or '—'}")
        lines.append(f"  ❌ Not Going ({len(not_going)}): {', '.join(_esc(n) for n in not_going) or '—'}")

    if meetup.status == "drafting":
        lines.append("Use /suggestdate and /suggestvenue to add options, then /startpoll to open voting.")

    return "\n".join(lines)


def format_history_item(meetup: Meetup, index: int) -> str:
    from utils.validators import from_iso, format_datetime_label

    status_icons = {
        "confirmed": "✅",
        "cancelled": "❌",
        "voting": "🗳️",
        "drafting": "📝",
    }
    icon = status_icons.get(meetup.status, "")
    if meetup.status == "cancelled":
        return f"{index}. {icon} <b>{_esc(meetup.title)}</b> — Cancelled"
    if meetup.confirmed_date:
        dt = from_iso(meetup.confirmed_date)
        date_str = format_datetime_label(dt)
        return f"{index}. {icon} <b>{_esc(meetup.title)}</b> — {date_str}"
    return f"{index}. {icon} <b>{_esc(meetup.title)}</b>"


def format_24h_reminder(meetup: Meetup, venue: Optional[Venue]) -> str:
    from utils.validators import from_iso, format_datetime_label
    lines = [f"⏰ <b>Reminder: {_esc(meetup.title)} is tomorrow!</b>", ""]
    if meetup.confirmed_date:
        dt = from_iso(meetup.confirmed_date)
        lines.append(f"📅 {format_datetime_label(dt)}")
    if venue:
        lines.append(f"📍 {_esc(venue.name)}")
        if venue.description:
            lines.append(f"   {_esc(venue.description)}")
        if venue.link:
            lines.append(f"🔗 {venue.link}")
    return "\n".join(lines)


def format_1h_reminder(meetup: Meetup, venue: Optional[Venue]) -> str:
    lines = [f"🚨 <b>{_esc(meetup.title)} starts in 1 hour!</b>", ""]
    if venue:
        lines.append(f"📍 <b>{_esc(venue.name)}</b>")
        if venue.description:
            lines.append(f"   {_esc(venue.description)}")
        if venue.link:
            lines.append(f"🔗 {venue.link}")
    lines.append("")
    lines.append("See you there! 🎉")
    return "\n".join(lines)


def format_nudge_message(meetup: Meetup, non_date_voters: list[str], non_venue_voters: list[str]) -> str:
    lines = [f"👋 <b>Still waiting on votes for {_esc(meetup.title)}!</b>", ""]
    if non_date_voters:
        names = ", ".join(_esc(n) for n in non_date_voters)
        lines.append(f"Haven't voted on dates yet: {names}")
    if non_venue_voters:
        names = ", ".join(_esc(n) for n in non_venue_voters)
        lines.append(f"Haven't voted on venue yet: {names}")
    lines.append("")
    lines.append("Use the poll above or /status to see options.")
    return "\n".join(lines)


def format_help_text() -> str:
    return (
        "<b>🤖 Meetup Bot Commands</b>\n\n"
        "<b>Anyone can use:</b>\n"
        "/newmeetup — Start planning a new meetup\n"
        "/suggestdate — Add a date option\n"
        "/suggestvenue — Add a venue option\n"
        "/status — View current meetup state\n"
        "/history — View last 5 meetups\n"
        "/help — Show this help message\n\n"
        "<b>Organiser only:</b>\n"
        "/startpoll — Open voting for the active meetup\n"
        "/editdates — Reset date options and votes\n"
        "/nudge — Ping members who haven't voted\n"
        "/confirm — Lock in the final date and venue\n"
        "/cancel — Cancel the active meetup"
    )


def format_confirm_results(
    meetup: Meetup,
    date_options: list[DateOption],
    venues: list[Venue],
    votes_by_option: dict[int, list[str]],
    votes_by_venue: dict[int, list[str]],
) -> str:
    lines = [f"<b>📊 Current Results for {_esc(meetup.title)}</b>", ""]

    lines.append("<b>Date votes:</b>")
    sorted_dates = sorted(date_options, key=lambda o: len(votes_by_option.get(o.id, [])), reverse=True)
    for i, opt in enumerate(sorted_dates):
        count = len(votes_by_option.get(opt.id, []))
        suffix = " 🏆 (most popular)" if i == 0 else ""
        lines.append(f"  • {_esc(opt.label)} — {count} vote{'s' if count != 1 else ''}{suffix}")

    lines.append("")
    if venues:
        lines.append("<b>Venue votes:</b>")
        sorted_venues = sorted(venues, key=lambda v: len(votes_by_venue.get(v.id, [])), reverse=True)
        for i, v in enumerate(sorted_venues):
            count = len(votes_by_venue.get(v.id, []))
            suffix = " 🏆 (most popular)" if i == 0 else ""
            lines.append(f"  • {_esc(v.name)} — {count} vote{'s' if count != 1 else ''}{suffix}")
        lines.append("")

    lines.append("Reply <b>yes</b> to confirm top results, or <b>pick</b> to choose manually.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Keyboard builders
# ---------------------------------------------------------------------------

def build_date_poll_keyboard(meetup_id: int, date_options: list[DateOption]) -> InlineKeyboardMarkup:
    rows = []
    for opt in date_options:
        rows.append([
            InlineKeyboardButton(
                text=opt.label,
                callback_data=f"vote_date:{meetup_id}:{opt.id}",
            )
        ])
    return InlineKeyboardMarkup(rows)


def build_venue_poll_keyboard(meetup_id: int, venues: list[Venue]) -> InlineKeyboardMarkup:
    rows = []
    for v in venues:
        label = v.name
        if v.description:
            label += f" — {v.description[:30]}{'…' if len(v.description) > 30 else ''}"
        rows.append([
            InlineKeyboardButton(
                text=label,
                callback_data=f"vote_venue:{meetup_id}:{v.id}",
            )
        ])
    return InlineKeyboardMarkup(rows)


def build_rsvp_keyboard(meetup_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Going", callback_data=f"rsvp:{meetup_id}:going"),
        InlineKeyboardButton("❓ Maybe", callback_data=f"rsvp:{meetup_id}:maybe"),
        InlineKeyboardButton("❌ Not Going", callback_data=f"rsvp:{meetup_id}:not_going"),
    ]])


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------

def _esc(text: Optional[str]) -> str:
    """Escape HTML special characters."""
    if not text:
        return ""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
