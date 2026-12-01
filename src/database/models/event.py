from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from database.models.subscriptable_mixin import SubscriptableMixin

ONLINE = "online"
MAJOR = "major"
REGIONAL = "regional"
# Types whose dates come from their start.gg tournament.
DATED_TYPES = (MAJOR, REGIONAL)


@dataclass
class Event(SubscriptableMixin):
    """One organizer's event (events design 3.2).

    Stored as PK = "ORG#<organizer_id>", SK = "EVENT#<event_id>". An online
    event has `frequency`; a major or regional has `start_at`/`end_at`, UTC
    ISO 8601 times (2027-02-14T15:00:00Z) that only ever come from start.gg.
    """
    class Keys:
        SK_EVENT_PREFIX = "EVENT#"

        EVENT_ID = "event_id"
        ORGANIZER_ID = "organizer_id"
        TYPE = "type"
        REGION = "region"
        NAME = "name"
        HOST_DISCORD_ID = "host_discord_id"
        HOST_NAME = "host_name"
        FREQUENCY = "frequency"
        START_AT = "start_at"
        END_AT = "end_at"
        DESCRIPTION = "description"
        EVENT_URL = "event_url"
        COMMUNITY_URL = "community_url"
        CREATED_AT = "created_at"
        UPDATED_AT = "updated_at"

    event_id: str = field(metadata={'db_key': Keys.EVENT_ID})
    organizer_id: str = field(metadata={'db_key': Keys.ORGANIZER_ID})
    event_type: str = field(metadata={'db_key': Keys.TYPE})
    region: str = field(metadata={'db_key': Keys.REGION})
    name: str = field(metadata={'db_key': Keys.NAME})
    host_discord_id: str = field(metadata={'db_key': Keys.HOST_DISCORD_ID})
    host_name: str = field(metadata={'db_key': Keys.HOST_NAME})
    frequency: Optional[str] = field(default=None, metadata={'db_key': Keys.FREQUENCY})
    start_at: Optional[str] = field(default=None, metadata={'db_key': Keys.START_AT})
    end_at: Optional[str] = field(default=None, metadata={'db_key': Keys.END_AT})
    description: Optional[str] = field(default=None, metadata={'db_key': Keys.DESCRIPTION})
    event_url: Optional[str] = field(default=None, metadata={'db_key': Keys.EVENT_URL})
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
            host_discord_id=record.get(cls.Keys.HOST_DISCORD_ID),
            host_name=record.get(cls.Keys.HOST_NAME),
            frequency=record.get(cls.Keys.FREQUENCY),
            start_at=record.get(cls.Keys.START_AT),
            end_at=record.get(cls.Keys.END_AT),
            description=record.get(cls.Keys.DESCRIPTION),
            event_url=record.get(cls.Keys.EVENT_URL),
            community_url=record.get(cls.Keys.COMMUNITY_URL),
            created_at=record.get(cls.Keys.CREATED_AT, ""),
            updated_at=record.get(cls.Keys.UPDATED_AT, ""),
        )
