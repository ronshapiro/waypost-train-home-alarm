"""SQLite persistence for the active train home alarm prompt per chat."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from waypost.api import PluginStorage, decode_timestamp, encode_timestamp

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS train_home_alarm_prompts (
  chat_jid TEXT PRIMARY KEY,
  prompt_date TEXT NOT NULL,
  sent_at TEXT NOT NULL
)
"""

_UPSERT_SQL = """
INSERT INTO train_home_alarm_prompts (chat_jid, prompt_date, sent_at)
VALUES (?, ?, ?)
ON CONFLICT(chat_jid) DO UPDATE SET
  prompt_date = excluded.prompt_date,
  sent_at = excluded.sent_at
"""

_SELECT_SQL = """
SELECT chat_jid, prompt_date, sent_at
FROM train_home_alarm_prompts
WHERE chat_jid = ?
"""


@dataclass(frozen=True)
class ActivePrompt:
  """The last train home alarm prompt sent to a chat."""

  chat_jid: str
  prompt_date: str  # YYYY-MM-DD in local time
  sent_at: datetime


class PromptStore:
  """Persists active train home alarm prompts in the shared plugin SQLite database."""

  def __init__(self, storage: PluginStorage) -> None:
    self._storage = storage

  async def ensure_schema(self) -> None:
    await self._storage.execute(_CREATE_TABLE_SQL)

  async def save_prompt(
    self,
    *,
    chat_jid: str,
    prompt_date: str,
    sent_at: datetime,
  ) -> None:
    await self.ensure_schema()
    await self._storage.execute(
      _UPSERT_SQL,
      (chat_jid, prompt_date, encode_timestamp(sent_at)),
    )

  async def load_prompt(self, chat_jid: str) -> ActivePrompt | None:
    await self.ensure_schema()
    rows = await self._storage.fetch_all(_SELECT_SQL, (chat_jid,))
    if not rows:
      return None
    row_chat_jid, prompt_date, sent_at_raw = rows[0]
    if (
      not isinstance(row_chat_jid, str)
      or not isinstance(prompt_date, str)
      or not isinstance(sent_at_raw, str)
    ):
      return None
    return ActivePrompt(
      chat_jid=row_chat_jid,
      prompt_date=prompt_date,
      sent_at=decode_timestamp(sent_at_raw),
    )

  async def prune_old_prompts(self, retention: timedelta, now: datetime) -> int:
    """Delete prompts older than `retention`. Returns the number of rows deleted."""
    if retention <= timedelta(0):
      return 0
    await self.ensure_schema()
    cutoff = encode_timestamp(now - retention)
    deleted = await self._storage.fetch_all(
      "DELETE FROM train_home_alarm_prompts WHERE sent_at < ? RETURNING 1",
      (cutoff,),
    )
    return len(deleted)
