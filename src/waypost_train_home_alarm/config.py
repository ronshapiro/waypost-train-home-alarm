"""Configuration schema for the `train_home_alarm` custom action."""

from __future__ import annotations

import re
from datetime import time
from typing import Self

from pydantic import BaseModel, ConfigDict
from waypost.api import ActionConfig, Defaults

_HH_MM_PATTERN = re.compile(r"(\d{1,2}):(\d{2})")


def parse_schedule_time(text: str) -> time:
  """Parse a 24-hour `HH:MM` clock string; raises ValueError if malformed."""
  match = _HH_MM_PATTERN.fullmatch(text.strip())
  if match is None:
    raise ValueError(f"invalid schedule_time {text!r}: expected HH:MM format")
  hour, minute = int(match.group(1)), int(match.group(2))
  if hour > 23 or minute > 59:
    raise ValueError(f"invalid schedule_time {text!r}: expected HH:MM format")
  return time(hour, minute)


class HomeAssistantCondition(BaseModel):
  """One Home Assistant entity requirement that must hold before sending."""

  model_config = ConfigDict(extra="forbid")

  entity_id: str
  expected_state: str = ""
  in_zone: str = ""


class TrainHomeAlarmConfig(ActionConfig):
  """YAML settings for one `train_home_alarm` rule action."""

  whatsapp_account: str = ""
  google_account: str = ""
  schedule_time: str
  calendar_id: str
  alarm_prefix: str
  event_title: str
  lead_minutes: int
  event_duration_minutes: int
  reminder_minutes: int
  prompt_message: str = "What time do you want an alarm for your train home?"
  home_assistant_conditions: list[HomeAssistantCondition] = []

  def with_defaults(self, defaults: Defaults) -> Self:
    return self.model_copy(
      update={"google_account": self.google_account or defaults.google_account}
    )

  def get_schedule_time(self) -> time:
    return parse_schedule_time(self.schedule_time)
