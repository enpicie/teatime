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
    """One event (events design 3.2), owned by whoever posted it.

    Stored as PK = "ORG#<owner_id>", SK = "EVENT#<event_id>". The owner is
    read from the key, never from an attribute, so items written before the
    owner attribute was renamed (they carry `organizer_id`) need no migration.
    An online event has `frequency` and an organizer (the person shown on the
    page); a major or regional has no organizer and has `start_at`/`end_at`,
    UTC ISO 8601 times (2027-02-14T15:00:00Z) that only ever come from start.gg.
    A major or regional may also have `icon_url` (the square icon) and
    `banner_url` (the wide header), links to its start.gg tournament's images,
    likewise only ever from start.gg; an online event has neither.
    """
    class Keys:
        PK_ORG_PREFIX = "ORG#"
        SK_EVENT_PREFIX = "EVENT#"
        PK = "PK"

        EVENT_ID = "event_id"
        OWNER_ID = "owner_id"
        TYPE = "type"
        REGION = "region"
        NAME = "name"
        ORGANIZER_DISCORD_ID = "organizer_discord_id"
        ORGANIZER_NAME = "organizer_name"
        FREQUENCY = "frequency"
        START_AT = "start_at"
        END_AT = "end_at"
        DESCRIPTION = "description"
        EVENT_URL = "event_url"
        COMMUNITY_URL = "community_url"
        # MIRROR: jobs/deferred_worker/startgg_dates.py IMAGE_FIELDS — keep in sync.
        ICON_URL = "icon_url"
        BANNER_URL = "banner_url"
        CREATED_AT = "created_at"
        UPDATED_AT = "updated_at"

    event_id: str = field(metadata={'db_key': Keys.EVENT_ID})
    owner_id: str = field(metadata={'db_key': Keys.OWNER_ID})
    event_type: str = field(metadata={'db_key': Keys.TYPE})
    region: str = field(metadata={'db_key': Keys.REGION})
    name: str = field(metadata={'db_key': Keys.NAME})
    organizer_discord_id: Optional[str] = field(default=None, metadata={'db_key': Keys.ORGANIZER_DISCORD_ID})
    organizer_name: Optional[str] = field(default=None, metadata={'db_key': Keys.ORGANIZER_NAME})
    frequency: Optional[str] = field(default=None, metadata={'db_key': Keys.FREQUENCY})
    start_at: Optional[str] = field(default=None, metadata={'db_key': Keys.START_AT})
    end_at: Optional[str] = field(default=None, metadata={'db_key': Keys.END_AT})
    description: Optional[str] = field(default=None, metadata={'db_key': Keys.DESCRIPTION})
    event_url: Optional[str] = field(default=None, metadata={'db_key': Keys.EVENT_URL})
    community_url: Optional[str] = field(default=None, metadata={'db_key': Keys.COMMUNITY_URL})
    icon_url: Optional[str] = field(default=None, metadata={'db_key': Keys.ICON_URL})
    banner_url: Optional[str] = field(default=None, metadata={'db_key': Keys.BANNER_URL})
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
            owner_id=record[cls.Keys.PK].removeprefix(cls.Keys.PK_ORG_PREFIX),
            event_type=record.get(cls.Keys.TYPE),
            region=record.get(cls.Keys.REGION),
            name=record.get(cls.Keys.NAME),
            organizer_discord_id=record.get(cls.Keys.ORGANIZER_DISCORD_ID),
            organizer_name=record.get(cls.Keys.ORGANIZER_NAME),
            frequency=record.get(cls.Keys.FREQUENCY),
            start_at=record.get(cls.Keys.START_AT),
            end_at=record.get(cls.Keys.END_AT),
            description=record.get(cls.Keys.DESCRIPTION),
            event_url=record.get(cls.Keys.EVENT_URL),
            community_url=record.get(cls.Keys.COMMUNITY_URL),
            icon_url=record.get(cls.Keys.ICON_URL),
            banner_url=record.get(cls.Keys.BANNER_URL),
            created_at=record.get(cls.Keys.CREATED_AT, ""),
            updated_at=record.get(cls.Keys.UPDATED_AT, ""),
        )
