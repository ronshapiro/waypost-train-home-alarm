"""End-to-end tests for `TrainHomeAlarmAction` and time reply parser."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import TypeVar

import pytest
from waypost.api import (
  AgyResult,
  AlertLevel,
  CalendarEventResult,
  ChatMessageRecord,
  ChatReactionRecord,
  Defaults,
  GmailSendResult,
  GogError,
  HomeAssistantError,
  HomeAssistantState,
  IncomingMessage,
  MessagePreview,
  RuleInfo,
  SqlValue,
)

from waypost_train_home_alarm import (
  HomeAssistantCondition,
  TrainHomeAlarmAction,
  TrainHomeAlarmConfig,
  TrainHomeAlarmError,
)
from waypost_train_home_alarm.parser import parse_alarm_time

ISRAEL_TZ = timezone(timedelta(hours=2))
GROUP_JID = "123456789@g.us"
_T = TypeVar("_T")


class InMemorySqliteStorage:
  """Minimal `PluginStorage` backed by a temp SQLite file for testing."""

  def __init__(self, path: Path) -> None:
    self._connection = sqlite3.connect(path)

  async def execute(self, sql: str, parameters: tuple[SqlValue, ...] = ()) -> None:
    with self._connection:
      self._connection.execute(sql, parameters)

  async def execute_many(self, sql: str, parameter_rows: list[tuple[SqlValue, ...]]) -> None:
    with self._connection:
      self._connection.executemany(sql, parameter_rows)

  async def fetch_all(
    self, sql: str, parameters: tuple[SqlValue, ...] = ()
  ) -> list[tuple[SqlValue, ...]]:
    cursor = self._connection.execute(sql, parameters)
    return list(cursor.fetchall())

  def close(self) -> None:
    self._connection.close()


@dataclass
class FakeAppView:
  defaults: Defaults = field(default_factory=Defaults)
  accounts: set[str] = field(default_factory=lambda: {"rondo_prepaid"})
  has_home_assistant: bool = True

  def has_account(self, name: str) -> bool:
    return name in self.accounts


@dataclass
class FakeWhatsApp:
  sent: list[tuple[str | None, str, str]] = field(default_factory=list)
  reactions: list[tuple[str | None, str, str, str, str]] = field(default_factory=list)

  def send_text(self, account: str | None, jid: str, text: str) -> Awaitable[None]:
    async def send() -> None:
      self.sent.append((account, jid, text))

    return send()

  def send_reaction(
    self, account: str | None, jid: str, message_id: str, sender_jid: str, emoji: str
  ) -> Awaitable[None]:
    async def react() -> None:
      self.reactions.append((account, jid, message_id, sender_jid, emoji))

    return react()

  def send_image(
    self, account: str | None, jid: str, image: bytes, caption: str = ""
  ) -> Awaitable[None]:
    raise NotImplementedError

  def send_video(
    self, account: str | None, jid: str, video: bytes, caption: str = ""
  ) -> Awaitable[None]:
    raise NotImplementedError

  def send_audio(
    self, account: str | None, jid: str, audio: bytes, ptt: bool = False
  ) -> Awaitable[None]:
    raise NotImplementedError

  def send_document(
    self,
    account: str | None,
    jid: str,
    document: bytes,
    caption: str = "",
    file_name: str = "",
    mime_type: str = "",
  ) -> Awaitable[None]:
    raise NotImplementedError

  def mark_read(
    self,
    account: str | None,
    jid: str,
    message_ids: str | Sequence[str],
    sender_jid: str,
    *,
    timestamp: datetime | None = None,
  ) -> Awaitable[None]:
    async def noop() -> None:
      return None

    return noop()

  def mark_chat_read(
    self,
    account: str | None,
    jid: str,
    *,
    last_message_timestamp: datetime | None = None,
    last_message_id: str = "",
    last_message_sender_jid: str = "",
    last_message_from_me: bool = False,
  ) -> Awaitable[None]:
    async def noop() -> None:
      return None

    return noop()

  def send_text_from_thread(
    self,
    account: str | None,
    jid: str,
    text: str,
    timeout: timedelta = timedelta(seconds=30),
  ) -> None:
    raise AssertionError("not used")


@dataclass
class FakeGog:
  calendar_calls: list[dict[str, object]] = field(default_factory=list)
  fail_calendar: str | None = None

  async def gmail_send(
    self,
    *,
    account: str,
    to: str,
    subject: str,
    html_body: str,
    attachments: Sequence[str] = (),
    bcc: str = "",
  ) -> GmailSendResult:
    raise NotImplementedError

  async def gmail_reply(
    self,
    *,
    account: str,
    parent_message_id: str,
    to: str,
    html_body: str,
    attachments: Sequence[str] = (),
    bcc: str = "",
  ) -> GmailSendResult:
    raise NotImplementedError

  async def docs_cat(self, *, account: str, doc_id: str, tab: str = "") -> str:
    raise NotImplementedError

  async def docs_clear(self, *, account: str, doc_id: str, tab: str = "") -> None:
    raise NotImplementedError

  async def docs_write(self, *, account: str, doc_id: str, text: str, tab: str = "") -> None:
    raise NotImplementedError

  async def clear_and_set_text(
    self, *, account: str, doc_id: str, text: str, tab: str = ""
  ) -> None:
    raise NotImplementedError

  async def docs_raw(self, *, account: str, doc_id: str, tab: str) -> str:
    raise NotImplementedError

  async def docs_insert(
    self, *, account: str, doc_id: str, text: str, tab: str, index: int
  ) -> None:
    raise NotImplementedError

  async def docs_insert_table(
    self,
    *,
    account: str,
    doc_id: str,
    tab: str,
    index: int,
    values: Sequence[Sequence[str]],
  ) -> None:
    raise NotImplementedError

  async def docs_insert_image(
    self, *, account: str, doc_id: str, tab: str, file_path: str, at: str
  ) -> None:
    raise NotImplementedError

  async def docs_delete_text(self, *, account: str, doc_id: str, tab: str, at: str) -> None:
    raise NotImplementedError

  async def docs_delete_range(
    self, *, account: str, doc_id: str, tab: str, start: int, end: int
  ) -> None:
    raise NotImplementedError

  async def docs_format(
    self,
    *,
    account: str,
    doc_id: str,
    tab: str,
    match: str,
    named_style: str,
    match_all: bool = False,
    font_size: int | None = None,
    text_color: str = "",
  ) -> None:
    raise NotImplementedError

  async def sheets_get(
    self, *, account: str, spreadsheet_id: str, range_name: str
  ) -> list[list[str]]:
    raise NotImplementedError

  async def sheets_clear(self, *, account: str, spreadsheet_id: str, range_name: str) -> None:
    raise NotImplementedError

  async def sheets_update(
    self,
    *,
    account: str,
    spreadsheet_id: str,
    range_name: str,
    values: Sequence[Sequence[str]],
  ) -> None:
    raise NotImplementedError

  async def calendar_create(
    self,
    *,
    account: str,
    calendar_id: str,
    summary: str,
    start: datetime,
    end: datetime,
    description: str = "",
    location: str = "",
    reminders: Sequence[str] = (),
  ) -> CalendarEventResult:
    if self.fail_calendar is not None:
      raise GogError(self.fail_calendar)
    self.calendar_calls.append(
      {
        "account": account,
        "calendar_id": calendar_id,
        "summary": summary,
        "start": start,
        "end": end,
        "description": description,
        "location": location,
        "reminders": tuple(reminders),
      }
    )
    return CalendarEventResult(event_id="evt-1", html_link="https://calendar.google.com/evt-1")


class FakeAgy:
  async def run(
    self,
    task_name: str,
    group_name: str,
    prompt: str,
    timeout: float,
    effort: str = "",
    model: str = "",
  ) -> AgyResult:
    raise NotImplementedError


@dataclass
class FakeAlerts:
  reports: list[tuple[AlertLevel, str, str, str]] = field(default_factory=list)

  def report(self, level: AlertLevel, source: str, context: str, message: str) -> None:
    self.reports.append((level, source, context, message))


@dataclass
class FakeHomeAssistant:
  states: dict[str, HomeAssistantState] = field(default_factory=dict)
  fail_with: str | None = None

  async def get_state(self, entity_id: str) -> HomeAssistantState:
    if self.fail_with is not None:
      raise HomeAssistantError(self.fail_with)
    if entity_id not in self.states:
      raise HomeAssistantError(f"missing entity {entity_id}")
    return self.states[entity_id]

  async def call_service(
    self,
    domain: str,
    service: str,
    data: Mapping[str, object] | None = None,
  ) -> None:
    raise NotImplementedError


@dataclass
class FakeClock:
  current: datetime

  def __call__(self) -> datetime:
    return self.current


@dataclass
class FakeMessageHistory:
  own_identifiers: list[str] = field(default_factory=lambda: ["rondo_prepaid", "222"])

  async def get_latest_message_from_senders(
    self, chat_jid: str, sender_identifiers: Sequence[str], since: datetime
  ) -> ChatMessageRecord | None:
    raise NotImplementedError

  async def get_messages_since(self, chat_jid: str, since: datetime) -> list[ChatMessageRecord]:
    raise NotImplementedError

  async def get_reactions_for_message(
    self, chat_jid: str, target_message_id: str
  ) -> list[ChatReactionRecord]:
    raise NotImplementedError

  async def account_identifiers(self, account: str | None) -> list[str]:
    return list(self.own_identifiers)

  async def canonical_sender_id(self, sender_jid: str) -> str:
    return sender_jid.partition("@")[0].partition(":")[0]


@dataclass
class FakeContext:
  storage: InMemorySqliteStorage
  gog: FakeGog
  now: FakeClock
  home_assistant: FakeHomeAssistant | None = None
  whatsapp: FakeWhatsApp = field(default_factory=FakeWhatsApp)
  agy: FakeAgy = field(default_factory=FakeAgy)
  alerts: FakeAlerts = field(default_factory=FakeAlerts)
  messages: FakeMessageHistory = field(default_factory=FakeMessageHistory)
  defaults: Defaults = field(default_factory=Defaults)
  log: logging.Logger = field(default_factory=lambda: logging.getLogger("test.train_home_alarm"))

  def run_blocking(self, function: Callable[..., _T], /, *args: object) -> Awaitable[_T]:
    return asyncio.to_thread(function, *args)


@pytest.fixture
async def ctx(tmp_path: Path) -> AsyncIterator[FakeContext]:
  storage = InMemorySqliteStorage(tmp_path / "app.db")
  context = FakeContext(
    storage=storage,
    gog=FakeGog(),
    now=FakeClock(datetime(2026, 12, 14, 13, 0, tzinfo=ISRAEL_TZ)),
    home_assistant=FakeHomeAssistant(
      states={
        "device_tracker.ron": HomeAssistantState(
          entity_id="device_tracker.ron",
          state="Greater Tel Aviv",
          attributes={"in_zones": ["zone.greater_tel_aviv"]},
        )
      }
    ),
  )
  yield context
  storage.close()


def make_action(group_jid: str = GROUP_JID, **options: object) -> TrainHomeAlarmAction:
  data: dict[str, object] = {
    "whatsapp_account": "rondo_prepaid",
    "schedule_time": "13:00",
    "calendar_id": "primary",
    "alarm_prefix": "Alarm:",
    "event_title": "Train",
    "lead_minutes": 0,
    "event_duration_minutes": 5,
    "reminder_minutes": 1,
    "home_assistant_conditions": [
      HomeAssistantCondition(entity_id="device_tracker.ron", in_zone="zone.greater_tel_aviv")
    ],
    **options,
  }
  config = TrainHomeAlarmConfig.model_validate(data).with_defaults(
    Defaults(google_account="shapiro.rd@gmail.com")
  )
  return TrainHomeAlarmAction(config, RuleInfo(group_jid, 1))


def make_message(
  text: str,
  chat_jid: str = GROUP_JID,
  sender_jid: str = "111@s.whatsapp.net",
) -> IncomingMessage:
  return IncomingMessage(
    id="msg-1",
    chat_jid=chat_jid,
    group_name="Train Home",
    sender_jid=sender_jid,
    sender_name="Ron",
    sender_phone="+111",
    text=text,
    timestamp=datetime(2026, 12, 14, 13, 5, tzinfo=ISRAEL_TZ),
  )


@pytest.mark.parametrize(
  ("raw", "expected"),
  [
    ("17:30", time(17, 30)),
    (" 9:05 ", time(21, 5)),
    ("9:05am", time(9, 5)),
    ("405", time(16, 5)),
    ("4:05", time(16, 5)),
    ("1805", time(18, 5)),
    ("1205", time(12, 5)),
    ("0:15", time(0, 15)),
    ("5:30pm", time(17, 30)),
    ("5:30 PM", time(17, 30)),
    ("6 pm", time(18, 0)),
    ("12:15am", time(0, 15)),
    ("12:00pm", time(12, 0)),
  ],
)
def test_parse_alarm_time_valid(raw: str, expected: time):
  assert parse_alarm_time(raw) == expected


@pytest.mark.parametrize(
  "raw",
  ["", "no", "24:00", "17:60", "2500", "13pm", "0am", "17:30 tomorrow", "17"],
)
def test_parse_alarm_time_invalid(raw: str):
  assert parse_alarm_time(raw) is None


def test_wants_message_matches_non_empty_text():
  action = make_action()
  assert action.wants_message(MessagePreview(text="17:30", media_type=None))
  assert action.wants_message(MessagePreview(text="not today", media_type=None))
  assert not action.wants_message(MessagePreview(text="   ", media_type=None))


def test_validate_checks_ha_and_fields():
  app = FakeAppView(accounts={"rondo_prepaid"}, has_home_assistant=False)
  errors = make_action().validate(app)
  assert any("'home_assistant' is not configured" in error for error in errors)

  valid_app = FakeAppView(accounts={"rondo_prepaid"}, has_home_assistant=True)
  assert make_action().validate(valid_app) == []


async def test_send_prompt_when_at_work(ctx: FakeContext):
  sent = await make_action().send_prompt(ctx)
  assert sent
  assert ctx.whatsapp.sent == [
    ("rondo_prepaid", GROUP_JID, "What time do you want an alarm for your train home?")
  ]


async def test_send_prompt_skips_when_not_at_work(ctx: FakeContext):
  assert ctx.home_assistant is not None
  ctx.home_assistant.states["device_tracker.ron"] = HomeAssistantState(
    entity_id="device_tracker.ron",
    state="home",
    attributes={"in_zones": ["zone.home"]},
  )
  sent = await make_action().send_prompt(ctx)
  assert not sent
  assert ctx.whatsapp.sent == []


async def test_send_prompt_matches_in_zone_even_when_state_is_smaller_zone(ctx: FakeContext):
  assert ctx.home_assistant is not None
  ctx.home_assistant.states["device_tracker.ron"] = HomeAssistantState(
    entity_id="device_tracker.ron",
    state="Ron work",
    attributes={"in_zones": ["zone.ron_work", "zone.greater_tel_aviv"]},
  )
  assert await make_action().send_prompt(ctx)
  assert len(ctx.whatsapp.sent) == 1


async def test_scheduled_run_reports_ha_error_as_alert(ctx: FakeContext):
  assert ctx.home_assistant is not None
  ctx.home_assistant.fail_with = "connection refused"
  [schedule] = make_action().schedules()
  assert schedule.at == time(13, 0)
  await schedule.job(ctx)
  assert ctx.alerts.reports == [
    (
      AlertLevel.ERROR,
      "TrainHomeAlarm",
      GROUP_JID,
      "Execution failed: failed to read Home Assistant entity "
      "'device_tracker.ron': connection refused",
    )
  ]


async def test_send_prompt_requires_group_jid(ctx: FakeContext):
  with pytest.raises(TrainHomeAlarmError, match="rule missing group_jid"):
    await make_action(group_jid="").send_prompt(ctx)


async def test_reply_sets_calendar_alarm(ctx: FakeContext):
  action = make_action()
  assert await action.send_prompt(ctx)

  ctx.now.current = datetime(2026, 12, 14, 13, 5, tzinfo=ISRAEL_TZ)
  await action.handle(ctx, [make_message("17:30")])

  assert len(ctx.gog.calendar_calls) == 1
  expected_start = datetime(2026, 12, 14, 17, 30, tzinfo=ISRAEL_TZ)
  expected_end = expected_start + timedelta(minutes=5)
  assert ctx.gog.calendar_calls[0] == {
    "account": "shapiro.rd@gmail.com",
    "calendar_id": "primary",
    "summary": "Alarm: Train",
    "start": expected_start,
    "end": expected_end,
    "description": "Train home alarm for 17:30 scheduled via WhatsApp.",
    "location": "",
    "reminders": ("popup:1m",),
  }
  assert len(ctx.whatsapp.sent) == 1
  assert ctx.whatsapp.reactions == [
    ("rondo_prepaid", GROUP_JID, "msg-1", "111@s.whatsapp.net", "✅")
  ]


async def test_reply_with_compact_pm_time_sets_afternoon_alarm(ctx: FakeContext):
  action = make_action()
  assert await action.send_prompt(ctx)

  ctx.now.current = datetime(2026, 12, 14, 13, 5, tzinfo=ISRAEL_TZ)
  await action.handle(ctx, [make_message("405")])

  assert len(ctx.gog.calendar_calls) == 1
  assert ctx.gog.calendar_calls[0]["start"] == datetime(2026, 12, 14, 16, 5, tzinfo=ISRAEL_TZ)
  assert len(ctx.whatsapp.sent) == 1
  assert ctx.whatsapp.reactions == [
    ("rondo_prepaid", GROUP_JID, "msg-1", "111@s.whatsapp.net", "✅")
  ]


async def test_reply_with_unrecognized_time_reacts_only(ctx: FakeContext):
  action = make_action()
  assert await action.send_prompt(ctx)

  ctx.now.current = datetime(2026, 12, 14, 13, 5, tzinfo=ISRAEL_TZ)
  await action.handle(ctx, [make_message("maybe later")])

  assert ctx.gog.calendar_calls == []
  assert ctx.whatsapp.reactions == [
    ("rondo_prepaid", GROUP_JID, "msg-1", "111@s.whatsapp.net", "❌"),
  ]
  assert len(ctx.whatsapp.sent) == 1


async def test_own_message_is_ignored_even_with_active_prompt(ctx: FakeContext):
  action = make_action()
  assert await action.send_prompt(ctx)

  ctx.now.current = datetime(2026, 12, 14, 13, 5, tzinfo=ISRAEL_TZ)
  await action.handle(
    ctx,
    [
      make_message(
        "What time do you want an alarm for your train home?",
        sender_jid="222@s.whatsapp.net",
      )
    ],
  )

  assert ctx.gog.calendar_calls == []
  assert ctx.whatsapp.reactions == []
  assert len(ctx.whatsapp.sent) == 1


async def test_reply_ignored_without_active_prompt_today(ctx: FakeContext):
  action = make_action()
  await action.handle(ctx, [make_message("17:30")])
  assert ctx.gog.calendar_calls == []
  assert ctx.whatsapp.sent == []


async def test_reply_ignored_if_prompt_from_previous_day(ctx: FakeContext):
  action = make_action()
  assert await action.send_prompt(ctx)
  ctx.now.current = datetime(2026, 12, 15, 13, 5, tzinfo=ISRAEL_TZ)
  await action.handle(ctx, [make_message("17:30")])
  assert ctx.gog.calendar_calls == []
  assert len(ctx.whatsapp.sent) == 1


async def test_reply_reacts_only_if_time_already_passed(ctx: FakeContext):
  action = make_action()
  assert await action.send_prompt(ctx)
  ctx.now.current = datetime(2026, 12, 14, 18, 0, tzinfo=ISRAEL_TZ)
  await action.handle(ctx, [make_message("17:30")])
  assert ctx.gog.calendar_calls == []
  assert ctx.whatsapp.reactions == [
    ("rondo_prepaid", GROUP_JID, "msg-1", "111@s.whatsapp.net", "❌"),
  ]
  assert len(ctx.whatsapp.sent) == 1


async def test_reply_handles_calendar_error(ctx: FakeContext):
  action = make_action()
  assert await action.send_prompt(ctx)
  ctx.gog.fail_calendar = "calendar quota exceeded"
  ctx.now.current = datetime(2026, 12, 14, 13, 5, tzinfo=ISRAEL_TZ)
  await action.handle(ctx, [make_message("17:30")])

  assert ctx.alerts.reports == [
    (
      AlertLevel.ERROR,
      "TrainHomeAlarm",
      GROUP_JID,
      "Failed to create calendar alarm for 17:30: calendar quota exceeded",
    )
  ]
  assert ctx.whatsapp.reactions == [
    ("rondo_prepaid", GROUP_JID, "msg-1", "111@s.whatsapp.net", "❌"),
  ]
  assert len(ctx.whatsapp.sent) == 1


async def test_trim_cache_removes_expired_prompts_and_keeps_recent_ones(ctx: FakeContext):
  from waypost_train_home_alarm.store import PromptStore

  store = PromptStore(ctx.storage)
  await store.save_prompt(
    chat_jid="old@g.us",
    prompt_date="2026-12-10",
    sent_at=ctx.now.current - timedelta(days=3),
  )
  await store.save_prompt(
    chat_jid="recent@g.us",
    prompt_date="2026-12-14",
    sent_at=ctx.now.current - timedelta(hours=4),
  )
  action = make_action()
  assert await action.trim_cache(ctx) == 1
  assert await store.load_prompt("old@g.us") is None
  assert await store.load_prompt("recent@g.us") is not None
