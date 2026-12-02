from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional, List, Callable
from discord import AppCommandOptionType

if TYPE_CHECKING:
    from aws_services import AWSServices
    from commands.models.discord_event import DiscordEvent
    from commands.models.autocomplete_response import AutocompleteResponse

@dataclass
class ParamChoice:
    name: str
    value: Any

@dataclass
class CommandParam:
  name: str
  description: str # Max allowed length by Discord is 100 chars.
  param_type: AppCommandOptionType
  required: bool
  choices: Optional[List[ParamChoice]]
  autocomplete: bool = False
  autocomplete_handler: Optional[Callable[["DiscordEvent", "AWSServices"], "AutocompleteResponse"]] = None
  # String options only; Discord allows 0-6000 and 1-6000.
  min_length: Optional[int] = None
  max_length: Optional[int] = None
  # Attachment options only: the extensions Discord's picker offers (max 10).
  # It matches the extension only, so it is a convenience, never a check.
  file_types: Optional[List[str]] = None

  def to_dict(self) -> dict:
      param_dict = {
          "name": self.name,
          "description": self.description or "No description",
          "type": self.param_type.value,
          "required": self.required,
      }
      # Discord takes `autocomplete` on string, integer and number options only.
      if self.param_type != AppCommandOptionType.attachment:
          param_dict["autocomplete"] = self.autocomplete
      if self.choices:
          param_dict["choices"] = [{"name": choice.name, "value": choice.value} for choice in self.choices]
      if self.min_length is not None:
          param_dict["min_length"] = self.min_length
      if self.max_length is not None:
          param_dict["max_length"] = self.max_length
      if self.file_types:
          param_dict["file_types"] = list(self.file_types)
      return param_dict
