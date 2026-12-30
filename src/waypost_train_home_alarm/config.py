"""Configuration schema for the `train_home_alarm` custom action."""

from __future__ import annotations

from datetime import time
from typing import Self

from pydantic import BaseModel, ConfigDict
from waypost.api import ActionConfig, Defaults
from waypost.parsing import parse_clock_time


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
    return parse_clock_time(self.schedule_time, field_name="schedule_time")
