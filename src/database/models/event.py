from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from database.models.subscriptable_mixin import SubscriptableMixin

# Kinds (docs/events-design.md, "Kinds and types").
# MIRROR: jobs/deferred_worker/startgg_lookup.py STANDALONE — keep in sync.
SERIES = "series"
STANDALONE = "standalone"

# Types. A series is always online; a standalone event is any of the three.
ONLINE = "online"
MAJOR = "major"
REGIONAL = "regional"

# Game codes, in the order every stored list keeps ("Games").
# MIRROR: jobs/deferred_worker/worker_startgg_api.py STARTGG_VIDEOGAME_IDS keys — keep in sync.
AACC = "aacc"
LUMINA = "lumina"
GAMES = (AACC, LUMINA)


@dataclass
class Event(SubscriptableMixin):
    """One event (docs/events-design.md, "Fields"), owned by whoever posted it.

    Stored as PK = "ORG#<owner_id>", SK = "EVENT#<event_id>". The owner is
    read from the key, never from an attribute, so items written before the
    owner attribute was renamed (they carry `organizer_id`) need no migration.

    `kind` and `event_type` make one of four pairs: a series is online, with
    `frequency`; a standalone event is online, major or regional, with
    `start_at` / `end_at` in UTC (2027-02-14T15:00:00Z): an online event's
    from start.gg when its link is a start.gg one and the lookup works, else
    typed in its `timezone` (an IANA name); a major's or regional's only from
    start.gg. An online record with a start.gg link also has `current_dates`: a map
    from each of its game codes to {"start_at", "end_at"}, that game's next
    start at the tournament its link leads to now, only ever from start.gg.
    `synced_at` is when start.gg was last read for any record.
    `games` is a list of game codes; the organizer is the creator. Any event may have `icon_url` and `banner_url`, only ever from
    start.gg. A record written by hand may hold anything, so every field is
    read as stored and checked where it is used.
    """
    class Keys:
        PK_ORG_PREFIX = "ORG#"
        SK_EVENT_PREFIX = "EVENT#"
        PK = "PK"

        EVENT_ID = "event_id"
        OWNER_ID = "owner_id"
        KIND = "kind"
        TYPE = "type"
        GAMES = "games"
        REGION = "region"
        NAME = "name"
        ORGANIZER_DISCORD_ID = "organizer_discord_id"
        ORGANIZER_NAME = "organizer_name"
        FREQUENCY = "frequency"
        START_AT = "start_at"
        END_AT = "end_at"
        TIMEZONE = "timezone"
        # MIRROR: jobs/deferred_worker/startgg_lookup.py CURRENT_DATES, SYNCED_AT — keep in sync.
        # Name it through a placeholder in any expression, as every attribute
        # the worker writes is (CURRENT is a DynamoDB reserved word).
        CURRENT_DATES = "current_dates"
        SYNCED_AT = "synced_at"
        DESCRIPTION = "description"
        EVENT_URL = "event_url"
        COMMUNITY_URL = "community_url"
        # MIRROR: jobs/deferred_worker/startgg_lookup.py IMAGE_FIELDS — keep in sync.
        ICON_URL = "icon_url"
        BANNER_URL = "banner_url"
        CREATED_AT = "created_at"
        UPDATED_AT = "updated_at"

    event_id: str = field(metadata={'db_key': Keys.EVENT_ID})
    owner_id: str = field(metadata={'db_key': Keys.OWNER_ID})
    kind: Optional[str] = field(metadata={'db_key': Keys.KIND})
    event_type: Optional[str] = field(metadata={'db_key': Keys.TYPE})
    games: Optional[List[str]] = field(metadata={'db_key': Keys.GAMES})
    region: Optional[str] = field(metadata={'db_key': Keys.REGION})
    name: str = field(metadata={'db_key': Keys.NAME})
    organizer_discord_id: Optional[str] = field(default=None, metadata={'db_key': Keys.ORGANIZER_DISCORD_ID})
    organizer_name: Optional[str] = field(default=None, metadata={'db_key': Keys.ORGANIZER_NAME})
    frequency: Optional[str] = field(default=None, metadata={'db_key': Keys.FREQUENCY})
    start_at: Optional[str] = field(default=None, metadata={'db_key': Keys.START_AT})
    end_at: Optional[str] = field(default=None, metadata={'db_key': Keys.END_AT})
    timezone: Optional[str] = field(default=None, metadata={'db_key': Keys.TIMEZONE})
    current_dates: Optional[Dict[str, Dict[str, str]]] = field(default=None, metadata={'db_key': Keys.CURRENT_DATES})
    synced_at: Optional[str] = field(default=None, metadata={'db_key': Keys.SYNCED_AT})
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
            if value not in (None, "", [], {}):
                attributes[f.metadata['db_key']] = value
        return attributes

    @classmethod
    def from_dynamodb(cls, record: Dict[str, Any]) -> 'Event':
        return cls(
            event_id=record[cls.Keys.EVENT_ID],
            owner_id=record[cls.Keys.PK].removeprefix(cls.Keys.PK_ORG_PREFIX),
            kind=record.get(cls.Keys.KIND),
            event_type=record.get(cls.Keys.TYPE),
            games=record.get(cls.Keys.GAMES),
            region=record.get(cls.Keys.REGION),
            name=record.get(cls.Keys.NAME) or "",
            organizer_discord_id=record.get(cls.Keys.ORGANIZER_DISCORD_ID),
            organizer_name=record.get(cls.Keys.ORGANIZER_NAME),
            frequency=record.get(cls.Keys.FREQUENCY),
            start_at=record.get(cls.Keys.START_AT),
            end_at=record.get(cls.Keys.END_AT),
            timezone=record.get(cls.Keys.TIMEZONE),
            current_dates=record.get(cls.Keys.CURRENT_DATES),
            synced_at=record.get(cls.Keys.SYNCED_AT),
            description=record.get(cls.Keys.DESCRIPTION),
            event_url=record.get(cls.Keys.EVENT_URL),
            community_url=record.get(cls.Keys.COMMUNITY_URL),
            icon_url=record.get(cls.Keys.ICON_URL),
            banner_url=record.get(cls.Keys.BANNER_URL),
            created_at=record.get(cls.Keys.CREATED_AT, ""),
            updated_at=record.get(cls.Keys.UPDATED_AT, ""),
        )
