from dataclasses import dataclass
from typing import Optional


@dataclass
class Meetup:
    id: int
    group_id: int
    title: str
    description: Optional[str]
    organiser_id: int
    organiser_name: str
    status: str  # drafting | voting | confirmed | cancelled
    confirmed_date: Optional[str]        # ISO 8601
    confirmed_venue_id: Optional[int]
    created_at: str
    updated_at: str


@dataclass
class DateOption:
    id: int
    meetup_id: int
    label: str         # e.g. "Sat 14 Jun, 7:00 PM"
    datetime_iso: str  # ISO 8601


@dataclass
class DateVote:
    id: int
    meetup_id: int
    date_option_id: int
    user_id: int
    user_name: str


@dataclass
class Venue:
    id: int
    meetup_id: int
    name: str
    description: Optional[str]
    link: Optional[str]


@dataclass
class VenueVote:
    id: int
    meetup_id: int
    venue_id: int
    user_id: int
    user_name: str


@dataclass
class RSVP:
    id: int
    meetup_id: int
    user_id: int
    user_name: str
    status: str       # going | not_going | maybe
    updated_at: str


@dataclass
class NudgeLog:
    id: int
    meetup_id: int
    sent_at: str      # ISO 8601
