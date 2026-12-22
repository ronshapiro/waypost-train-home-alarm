# waypost-train-home-alarm

Standalone custom action plugin for [`waypost`](https://github.com/ronshapiro/waypost).

## What It Does

1. Runs daily at `schedule_time` (e.g. `13:00` local time).
2. Checks configured Home Assistant entity states (for example, that `device_tracker.phone` is in `zone.work`).
3. Sends a WhatsApp prompt to the configured group asking what time you want an alarm for your train home, and persists today's prompt in SQLite.
4. When you reply with a time (e.g. `17:30`, `1730`, `5:30pm`), creates a Google Calendar event (`Alarm: Train` with a 5-minute duration and 1-minute popup reminder) and reacts with ✅ (or ❌ if the time cannot be parsed, has passed, or creation fails).

## Configuration in Waypost (`config.yaml`)

```yaml
plugins:
  - source: "git+https://github.com/ronshapiro/waypost-train-home-alarm.git"
    actions:
      - train_home_alarm

rules:
  - group_jid: "120363000000000000@g.us"
    actions:
      - train_home_alarm:
          whatsapp_account: secondary
          google_account: "you@example.com"
          schedule_time: "13:00"
          calendar_id: "primary"
          alarm_prefix: "Alarm:"
          event_title: "Train"
          lead_minutes: 0
          event_duration_minutes: 5
          reminder_minutes: 1
          home_assistant_conditions:
            - entity_id: "device_tracker.phone"
              in_zone: "zone.work"
```

## Development

```bash
uv run ruff check
uv run ruff format --check
uv run pyright
uv run pytest
```
