from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional

from database.models.subscriptable_mixin import SubscriptableMixin


def _to_id(value: Any) -> Optional[str]:
    """A Discord id as a string, whether Noah typed it as a string or a number."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, (int, Decimal)) and not isinstance(value, bool):
        return str(int(value))
    return None


@dataclass
class BotConfig(SubscriptableMixin):
    """Who may use the bot. One record, PK = SK = "CONFIG", written by
    scripts/seed_events.py.

    Read leniently because it can also be edited in the console: a single id or a list,
    strings or numbers. Anything else reads as unset.
    """
    class Keys:
        PK_CONFIG = "CONFIG"
        SK_CONFIG = "CONFIG"

        ORGANIZER_ROLE_ID = "organizer_role_id"
        ADMIN_DISCORD_IDS = "admin_discord_ids"

    organizer_role_id: Optional[str] = field(metadata={'db_key': Keys.ORGANIZER_ROLE_ID})
    admin_discord_ids: List[str] = field(metadata={'db_key': Keys.ADMIN_DISCORD_IDS})

    @classmethod
    def from_dynamodb(cls, record: Dict[str, Any]) -> 'BotConfig':
        admins = record.get(cls.Keys.ADMIN_DISCORD_IDS)
        if not isinstance(admins, (list, set, tuple)):
            admins = [admins]
        return cls(
            organizer_role_id=_to_id(record.get(cls.Keys.ORGANIZER_ROLE_ID)),
            admin_discord_ids=[i for i in (_to_id(a) for a in admins) if i],
        )
