"""The `train_home_alarm` action: daily work check + calendar alarm on time reply."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from waypost.api import (
  Action,
  ActionContext,
  AlertLevel,
  AppConfigView,
  DailySchedule,
  GogError,
  HomeAssistantError,
  IncomingMessage,
  MessagePreview,
  is_placeholder,
  is_valid_email_address,
)

from waypost_train_home_alarm.config import TrainHomeAlarmConfig
from waypost_train_home_alarm.parser import parse_alarm_time
from waypost_train_home_alarm.store import PromptStore

PROMPT_RUN_TIMEOUT = timedelta(minutes=2)
_PROMPT_RETENTION = timedelta(days=2)


class TrainHomeAlarmError(RuntimeError):
  """One scheduled train home alarm run failed."""


def _current_time(context: ActionContext) -> datetime:
  now = context.now()
  return now if now.tzinfo is not None else now.astimezone()


class TrainHomeAlarmAction(Action):
  type_name = "train_home_alarm"
  Config = TrainHomeAlarmConfig

  config: TrainHomeAlarmConfig

  def validate(self, app: AppConfigView) -> list[str]:
    errors: list[str] = []
    if not self.config.schedule_time.strip():
      errors.append(f"action {self.type_name!r} requires 'schedule_time'")
    elif not is_placeholder(self.config.schedule_time):
      try:
        self.config.get_schedule_time()
      except ValueError as error:
        errors.append(str(error))
    if self.config.google_account and not is_valid_email_address(self.config.google_account):
      errors.append(f"invalid google_account {self.config.google_account!r}")
    account = self.config.whatsapp_account.strip()
    if account and not app.has_account(account):
      errors.append(f"whatsapp account {account!r} not found in configured accounts")
    if not self.config.calendar_id.strip():
      errors.append(f"action {self.type_name!r} requires non-empty 'calendar_id'")
    if not self.config.event_title.strip():
      errors.append(f"action {self.type_name!r} requires non-empty 'event_title'")
    if not self.config.prompt_message.strip():
      errors.append(f"action {self.type_name!r} requires non-empty 'prompt_message'")
    if self.config.lead_minutes < 0:
      errors.append("lead_minutes must be non-negative")
    if self.config.event_duration_minutes <= 0:
      errors.append("event_duration_minutes must be positive")
    if self.config.reminder_minutes < 0:
      errors.append("reminder_minutes must be non-negative")
    if self.config.home_assistant_conditions:
      if not app.has_home_assistant:
        errors.append(
          f"action {self.type_name!r} defines 'home_assistant_conditions' but "
          "'home_assistant' is not configured"
        )
      for index, condition in enumerate(self.config.home_assistant_conditions, start=1):
        if not condition.entity_id.strip():
          errors.append(f"home_assistant_conditions[{index}]: 'entity_id' is required")
        if not condition.expected_state.strip() and not condition.in_zone.strip():
          errors.append(
            f"home_assistant_conditions[{index}]: 'expected_state' or 'in_zone' is required"
          )
    return errors

  def wants_message(self, message: MessagePreview) -> bool:
    return bool(message.text.strip())

  def batch_key(self) -> str:
    return f"{self.rule.group_jid}:{self.config.schedule_time}"

  def schedules(self) -> list[DailySchedule]:
    name = f"train-home-alarm {self.rule.group_jid.strip()}"
    return [DailySchedule(name, self.config.get_schedule_time(), self.run_scheduled)]

  async def trim_cache(self, ctx: ActionContext) -> int:
    store = PromptStore(ctx.storage)
    pruned = await store.prune_old_prompts(_PROMPT_RETENTION, ctx.now())
    if pruned:
      ctx.log.info(
        "[TrainHomeAlarm] Pruned %d expired prompt(s) older than %s.", pruned, _PROMPT_RETENTION
      )
    return pruned

  async def run_scheduled(self, ctx: ActionContext) -> None:
    """Scheduled daily job: run with a timeout and report failures as ERROR alerts."""
    try:
      async with asyncio.timeout(PROMPT_RUN_TIMEOUT.total_seconds()):
        await self.send_prompt(ctx)
    except (TrainHomeAlarmError, TimeoutError) as error:
      message = str(error) or f"timed out after {PROMPT_RUN_TIMEOUT}"
      ctx.log.error("[TrainHomeAlarm Error] %s", message)
      ctx.alerts.report(
        AlertLevel.ERROR, "TrainHomeAlarm", self.rule.group_jid, f"Execution failed: {message}"
      )

  async def send_prompt(self, ctx: ActionContext) -> bool:
    """Check HA conditions, send WhatsApp prompt asking for train time, and persist state."""
    if not await self._check_home_assistant_conditions(ctx):
      return False

    group_jid = self.rule.group_jid.strip()
    if not group_jid:
      raise TrainHomeAlarmError("rule missing group_jid")

    whatsapp_account = self.config.whatsapp_account.strip() or None
    message_text = self.config.prompt_message.strip()
    try:
      await ctx.whatsapp.send_text(whatsapp_account, group_jid, message_text)
    except Exception as error:
      raise TrainHomeAlarmError(
        f"failed to send WhatsApp prompt to {group_jid}: {error}"
      ) from error

    now = _current_time(ctx)
    store = PromptStore(ctx.storage)
    await store.save_prompt(
      chat_jid=group_jid,
      prompt_date=now.date().isoformat(),
      sent_at=now,
    )
    ctx.log.info(
      "[TrainHomeAlarm] Sent train time prompt to %s via account %r.",
      group_jid,
      whatsapp_account or "primary",
    )
    return True

  async def handle(self, ctx: ActionContext, messages: list[IncomingMessage]) -> None:
    if not messages:
      return
    incoming = messages[0]
    if not incoming.text.strip():
      return

    whatsapp_account = self.config.whatsapp_account.strip() or None
    if await self._is_own_message(ctx, whatsapp_account, incoming.sender_jid):
      return

    store = PromptStore(ctx.storage)
    prompt = await store.load_prompt(incoming.chat_jid)
    now = _current_time(ctx)
    today_iso = now.date().isoformat()
    if prompt is None or prompt.prompt_date != today_iso:
      ctx.log.info(
        "[TrainHomeAlarm] Ignoring reply %r in %s: no active prompt for %s.",
        incoming.text.strip(),
        incoming.chat_jid,
        today_iso,
      )
      return

    alarm_time = parse_alarm_time(incoming.text)
    if alarm_time is None:
      await self._try_react(ctx, whatsapp_account, incoming, "❌")
      return

    target_datetime = datetime.combine(now.date(), alarm_time, tzinfo=now.tzinfo)
    alarm_start = target_datetime - timedelta(minutes=self.config.lead_minutes)
    if alarm_start <= now:
      await self._try_react(ctx, whatsapp_account, incoming, "❌")
      return

    alarm_end = alarm_start + timedelta(minutes=self.config.event_duration_minutes)
    prefix = self.config.alarm_prefix.strip()
    title = self.config.event_title.strip()
    summary = f"{prefix} {title}" if prefix else title
    description = f"Train home alarm for {alarm_start.strftime('%H:%M')} scheduled via WhatsApp."
    reminders = (f"popup:{self.config.reminder_minutes}m",)

    try:
      result = await ctx.gog.calendar_create(
        account=self.config.google_account,
        calendar_id=self.config.calendar_id.strip(),
        summary=summary,
        start=alarm_start,
        end=alarm_end,
        description=description,
        reminders=reminders,
      )
    except GogError as error:
      ctx.log.error("[TrainHomeAlarm Error] Failed to create calendar alarm: %s", error)
      ctx.alerts.report(
        AlertLevel.ERROR,
        "TrainHomeAlarm",
        incoming.chat_jid,
        f"Failed to create calendar alarm for {alarm_start.strftime('%H:%M')}: {error}",
      )
      await self._try_react(ctx, whatsapp_account, incoming, "❌")
      return

    ctx.log.info(
      "[TrainHomeAlarm] Created calendar alarm %r (event_id=%s) at %s.",
      summary,
      result.event_id,
      alarm_start.isoformat(),
    )
    await self._try_react(ctx, whatsapp_account, incoming, "✅")

  async def _is_own_message(
    self, ctx: ActionContext, whatsapp_account: str | None, sender_jid: str
  ) -> bool:
    """Return True if `sender_jid` belongs to the configured bot WhatsApp account."""
    own_identifiers = await ctx.messages.account_identifiers(whatsapp_account)
    if not own_identifiers:
      return False
    canonical_sender = await ctx.messages.canonical_sender_id(sender_jid)
    return canonical_sender in own_identifiers or sender_jid in own_identifiers

  async def _try_react(
    self,
    ctx: ActionContext,
    whatsapp_account: str | None,
    incoming: IncomingMessage,
    emoji: str,
  ) -> None:
    """Send an emoji reaction to `incoming`, logging a warning if the reaction fails."""
    try:
      await ctx.whatsapp.send_reaction(
        whatsapp_account, incoming.chat_jid, incoming.id, incoming.sender_jid, emoji
      )
    except Exception as error:
      ctx.log.warning(
        "[TrainHomeAlarm Warning] Failed to react %s to %s: %s",
        emoji,
        incoming.id,
        error,
      )

  async def _check_home_assistant_conditions(self, ctx: ActionContext) -> bool:
    if not self.config.home_assistant_conditions:
      return True
    client = ctx.home_assistant
    if client is None:
      raise TrainHomeAlarmError("home_assistant_conditions configured but Home Assistant is unset")
    for condition in self.config.home_assistant_conditions:
      entity_id = condition.entity_id.strip()
      expected = condition.expected_state.strip()
      in_zone = condition.in_zone.strip()
      try:
        entity_state = await client.get_state(entity_id)
      except HomeAssistantError as error:
        raise TrainHomeAlarmError(
          f"failed to read Home Assistant entity {entity_id!r}: {error}"
        ) from error
      if expected:
        actual = entity_state.state.strip()
        if actual.casefold() != expected.casefold():
          ctx.log.info(
            "[TrainHomeAlarm] Skipping: Home Assistant entity %s is %r (expected %r).",
            entity_id,
            actual,
            expected,
          )
          return False
      if in_zone:
        raw_zones = entity_state.attributes.get("in_zones")
        zones = (
          [str(zone).strip().casefold() for zone in raw_zones]
          if isinstance(raw_zones, list | tuple)
          else []
        )
        if in_zone.casefold() not in zones:
          ctx.log.info(
            "[TrainHomeAlarm] Skipping: Home Assistant entity %s in_zones=%r (expected %r).",
            entity_id,
            raw_zones,
            in_zone,
          )
          return False
    return True
