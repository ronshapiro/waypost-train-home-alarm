"""Time reply parser for the `train_home_alarm` action."""

from __future__ import annotations

import re
from datetime import time

_CLOCK_24H_PATTERN = re.compile(r"(\d{1,2}):(\d{2})")
_COMPACT_24H_PATTERN = re.compile(r"(\d{1,2})(\d{2})")
_CLOCK_12H_PATTERN = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)", re.IGNORECASE)


def _assume_pm_if_ambiguous(hour: int, minute: int) -> time | None:
  """Validate 24-hour clock bounds and interpret 1..11 without meridiem as PM."""
  if hour > 23 or minute > 59:
    return None
  if 1 <= hour <= 11:
    hour += 12
  return time(hour, minute)


def parse_alarm_time(text: str) -> time | None:
  """Parse a user-replied time (`17:30`, `1730`, `405`, `5:30pm`), assuming PM for 1..11."""
  stripped = text.strip()
  if not stripped:
    return None

  match_12h = _CLOCK_12H_PATTERN.fullmatch(stripped)
  if match_12h is not None:
    hour = int(match_12h.group(1))
    minute = int(match_12h.group(2)) if match_12h.group(2) is not None else 0
    meridiem = match_12h.group(3).lower()
    if hour < 1 or hour > 12 or minute > 59:
      return None
    if meridiem == "am":
      hour = 0 if hour == 12 else hour
    else:
      hour = 12 if hour == 12 else hour + 12
    return time(hour, minute)

  for pattern in (_CLOCK_24H_PATTERN, _COMPACT_24H_PATTERN):
    match = pattern.fullmatch(stripped)
    if match is not None:
      return _assume_pm_if_ambiguous(int(match.group(1)), int(match.group(2)))

  return None
