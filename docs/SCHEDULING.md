# Scheduling — make it hourly

The autopilot is one command. Scheduling is just running that command on a timer. Pick your environment.

```bash
python clips_auto/plan.py
```

Each run discovers one fresh source, clips it, and (if `post.mode: auto`) uploads. The dedupe ledger guarantees the next run picks something new.

## Claude Cowork (recommended)

Open the repo folder in Cowork and ask:

> "Every hour, run `python clips_auto/plan.py` in this folder and summarise what it posted."

Cowork creates a scheduled task and runs it on the hour. Because the agent has the folder mounted, it can also report failures, retry, or pause when you ask. To stop, tell Cowork to cancel the scheduled task.

For a lighter touch, schedule `--no-upload` and review the clips yourself before posting:

> "Each morning at 8am, run `python clips_auto/plan.py --no-upload` and show me the clips."

## cron (macOS / Linux)

```bash
crontab -e
```

```cron
# top of every hour
0 * * * * cd /path/to/shorts-autopilot && /path/to/.venv/bin/python clips_auto/plan.py >> autopilot.log 2>&1
```

Use absolute paths to both the repo and the venv's Python. `cd` first so `.env` and `channel.yaml` resolve.

## Windows Task Scheduler

1. Create Task → Trigger: **Daily**, repeat **every 1 hour** indefinitely.
2. Action: **Start a program**
   - Program: `C:\path\to\shorts-autopilot\.venv\Scripts\python.exe`
   - Arguments: `clips_auto\plan.py`
   - Start in: `C:\path\to\shorts-autopilot`
3. Tick "Run whether user is logged on or not" if you want it headless.

Or one line via PowerShell:

```powershell
schtasks /create /tn "ShortsAutopilot" /tr "cmd /c cd /d C:\path\to\shorts-autopilot && .venv\Scripts\python.exe clips_auto\plan.py" /sc hourly
```

## systemd timer (Linux servers)

`/etc/systemd/system/shorts-autopilot.service`
```ini
[Service]
Type=oneshot
WorkingDirectory=/path/to/shorts-autopilot
ExecStart=/path/to/.venv/bin/python clips_auto/plan.py
```

`/etc/systemd/system/shorts-autopilot.timer`
```ini
[Timer]
OnCalendar=hourly
Persistent=true
[Install]
WantedBy=timers.target
```

```bash
systemctl enable --now shorts-autopilot.timer
```

## How often is sensible?

Hourly is the design point, but it's bounded by supply and limits:
- **New channels** have low daily upload caps — start at a few runs a day, not 24.
- **Discovery quota** is generous (~100 units/run vs 10k/day), not a constraint.
- If discovery keeps finding nothing new, your `keywords` are too narrow or `lookback_days` too short. Widen them rather than running more often.

A practical rhythm for a fresh channel: 3–6 runs a day, privacy `private` or `unlisted`, until you've reviewed enough output to trust it public.
