from dataclasses import dataclass
from typing import List, Optional, Tuple

from enums import DiscordCallbackType

# https://docs.discord.com/developers/components/reference
LABEL = 18        # a label (and optional description) wrapping one form field
TEXT_INPUT = 4
STRING_SELECT = 3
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
        return _label(self.label, self.description, text_input)


@dataclass
class SelectField:
    """A required single-choice dropdown in a form: a String Select inside a
    Label, which Discord allows in modals. Its choice comes back on submit as
    `values`, a list of the chosen option values (Component Reference,
    "String Select")."""
    custom_id: str
    label: str            # Discord limit: 45 characters
    options: List[Tuple[str, str]]  # (value, label); Discord limit: 25 options, 100 characters each
    default: Optional[str] = None   # the value shown selected when the form opens
    description: Optional[str] = None

    def to_dict(self) -> dict:
        select = {
            "type": STRING_SELECT,
            "custom_id": self.custom_id,
            "options": [{"label": label, "value": value, **({"default": True} if value == self.default else {})}
                        for value, label in self.options],
            "min_values": 1,
            "max_values": 1,
            "required": True,
        }
        return _label(self.label, self.description, select)


def _label(label: str, description: Optional[str], component: dict) -> dict:
    wrapped = {"type": LABEL, "label": label, "component": component}
    if description:
        wrapped["description"] = description
    return wrapped


class ModalResponse:
    """Opens a modal form (at most 5 fields) in answer to a command or button."""
    custom_id: str
    title: str
    fields: List[TextField | SelectField]

    def __init__(self, custom_id: str, title: str, fields: List[TextField | SelectField]):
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
