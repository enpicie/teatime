from dataclasses import dataclass
from typing import List, Optional

from enums import DiscordCallbackType

# https://discord.com/developers/docs/components/reference
LABEL = 18        # a label (and optional description) wrapping one modal field
TEXT_INPUT = 4
SHORT = 1
PARAGRAPH = 2


@dataclass
class TextField:
    custom_id: str
    label: str            # Discord limit: 45 characters
    max_length: int
    required: bool
    paragraph: bool = False
    value: Optional[str] = None
    description: Optional[str] = None  # shown under the label; Discord limit: 100 characters

    def to_dict(self) -> dict:
        text_input = {
            "type": TEXT_INPUT,
            "custom_id": self.custom_id,
            "style": PARAGRAPH if self.paragraph else SHORT,
            "min_length": 1 if self.required else 0,
            "max_length": self.max_length,
            "required": self.required,
        }
        if self.value:
            text_input["value"] = self.value
        label = {"type": LABEL, "label": self.label, "component": text_input}
        if self.description:
            label["description"] = self.description
        return label


class ModalResponse:
    """Opens a modal form (at most 5 fields) in answer to a command or button."""
    custom_id: str
    title: str
    fields: List[TextField]

    def __init__(self, custom_id: str, title: str, fields: List[TextField]):
        self.custom_id = custom_id
        self.title = title
        self.fields = fields

    def to_dict(self) -> dict:
        return {
            "type": DiscordCallbackType.MODAL,
            "data": {
                "custom_id": self.custom_id,
                "title": self.title,
                "components": [f.to_dict() for f in self.fields],
            },
        }
