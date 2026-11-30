from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from database.models.subscriptable_mixin import SubscriptableMixin

SERIES = "series"
MAJOR = "major"


@dataclass
class Event(SubscriptableMixin):
    """One organizer's event: a recurring series or a one-off major.

    Stored as PK = "ORG#<organizer_id>", SK = "EVENT#<event_id>". Series use
    date/time/timezone/every; majors use date and an optional end.
    """
    class Keys:
        SK_EVENT_PREFIX = "EVENT#"

        EVENT_ID = "event_id"
        ORGANIZER_ID = "organizer_id"
        TYPE = "type"
        REGION = "region"
        NAME = "name"
        HOST = "host"
        DATE = "date"
        END = "end"
        TIME = "time"
        TIMEZONE = "timezone"
        EVERY = "every"
        ABOUT = "about"
        REGISTER_URL = "register_url"
        COMMUNITY_URL = "community_url"
        CREATED_AT = "created_at"
        UPDATED_AT = "updated_at"

    event_id: str = field(metadata={'db_key': Keys.EVENT_ID})
    organizer_id: str = field(metadata={'db_key': Keys.ORGANIZER_ID})
    event_type: str = field(metadata={'db_key': Keys.TYPE})
    region: str = field(metadata={'db_key': Keys.REGION})
    name: str = field(metadata={'db_key': Keys.NAME})
    host: str = field(metadata={'db_key': Keys.HOST})
    date: str = field(metadata={'db_key': Keys.DATE})
    end: Optional[str] = field(default=None, metadata={'db_key': Keys.END})
    time: Optional[str] = field(default=None, metadata={'db_key': Keys.TIME})
    timezone: Optional[str] = field(default=None, metadata={'db_key': Keys.TIMEZONE})
    every: Optional[str] = field(default=None, metadata={'db_key': Keys.EVERY})
    about: Optional[str] = field(default=None, metadata={'db_key': Keys.ABOUT})
    register_url: Optional[str] = field(default=None, metadata={'db_key': Keys.REGISTER_URL})
    community_url: Optional[str] = field(default=None, metadata={'db_key': Keys.COMMUNITY_URL})
    created_at: str = field(default="", metadata={'db_key': Keys.CREATED_AT})
    updated_at: str = field(default="", metadata={'db_key': Keys.UPDATED_AT})

    def to_dynamodb(self) -> Dict[str, Any]:
        """Attributes to store, leaving out the optional ones that are empty."""
        attributes = {}
        for f in self.__dataclass_fields__.values():
            value = getattr(self, f.name)
            if value not in (None, ""):
                attributes[f.metadata['db_key']] = value
        return attributes

    @classmethod
    def from_dynamodb(cls, record: Dict[str, Any]) -> 'Event':
        return cls(
            event_id=record[cls.Keys.EVENT_ID],
            organizer_id=record[cls.Keys.ORGANIZER_ID],
            event_type=record.get(cls.Keys.TYPE),
            region=record.get(cls.Keys.REGION),
            name=record.get(cls.Keys.NAME),
            host=record.get(cls.Keys.HOST),
            date=record.get(cls.Keys.DATE),
            end=record.get(cls.Keys.END),
            time=record.get(cls.Keys.TIME),
            timezone=record.get(cls.Keys.TIMEZONE),
            every=record.get(cls.Keys.EVERY),
            about=record.get(cls.Keys.ABOUT),
            register_url=record.get(cls.Keys.REGISTER_URL),
            community_url=record.get(cls.Keys.COMMUNITY_URL),
            created_at=record.get(cls.Keys.CREATED_AT, ""),
            updated_at=record.get(cls.Keys.UPDATED_AT, ""),
        )
