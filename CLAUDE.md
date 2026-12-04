# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A personal accountability system on Windows: tracks app/website usage, tracks goals, and shows both in a local GUI. Current version: **v1.6**. The design docs in `design_docs/` are the source of truth for how it should behave; the root README is deliberately minimal. `monitoring_system/` and `computer_app/` have their own READMEs, and `monitoring_system/` also has its own CLAUDE.md (the detailed module map).

- `monitoring_system/` — the activity tracker (foreground app + browser-extension URL → CSVs), blocking, **work mode** (v1.5: allow-list-only blocking, inactivity/camera checks, work time log), and v1.6 **accountability**: work goal rules (3h+ every day, a 5-hour day every rolling 7 days, a free pass every 14 days), library days proven by a photo Claude checks, long-term goal 1 with subgoals proven by an image Claude checks, kill detection from the Windows event log, update windows, and one combined 9 AM Discord report to the friend of every violation. See `monitoring_system/CLAUDE.md`.
- `gui/app.py` — local GUI (Long-Term Goals home, monitoring summaries, Work Goals with library days / photo / free pass, Friend Reports; work mode button, today's work time and an update-window banner up top). Run via `RUN_GUI.py`.
- `computer_app/` — tray app (`launcher.py`) that runs the tracker in the background at login and opens the GUI. `build_exe.py` packages it as `ActivityTracker.exe` (a thin launcher that still runs the repo's `.py` files); `install_startup.ps1` installs shortcuts, or with `-Lockdown` the restart task.
- `RUN_ME.py` — runs the tracker in a terminal for testing (exits if the tray already runs it).
- `UPDATE_WINDOW.py` — `start | end | status`: opens a 2-hour update window (see below).
- `design_docs/` (gitignored, local only) — `v1.6_design.md` (current design), `v1.6_how_accountability_works.md` (user guide for the v1.6 rules), `v1.5_how_work_mode_works.md` (work mode, the allow list, turning on lockdown), `v1.5_design.md`. Gitignored because the v1.6 design names the secret goal.
- `deprecated/server/` (Pi API) and `deprecated/phone_app/` (Expo) — **paused, see below**. `deprecated/goal_system/` is the old goal list, unused since v1.6 (`Long_Term_Goals.py` replaced it; nothing imports it).

## Lockdown is on

The user turned on all of v1.5 part 1 ("make it hard to turn off"): `Config.LOCKDOWN_ENABLED = True` (a browser whose extension isn't reporting gets closed) and `Config.WORK_MODE_ENFORCE = True` (work mode blocks anything not on the allow list; `False` is "learning" mode, which records apps/sites into the list instead). The once-a-minute restart task comes from `install_startup.ps1 -Lockdown` (admin). Don't turn any of these off unless asked. (The tray icon has no right-click menu / Quit at all: left-click opens the GUI, and the app is stopped by ending ActivityTracker.exe in Task Manager. With the task installed, it comes back within a minute; rebuilding the exe needs `Disable-ScheduledTask -TaskName "Activity Tracker"` from an admin PowerShell first, then `Enable-ScheduledTask` afterwards.)

## Update windows: never just kill the tracker

Since v1.6, the tracker stopping outside an **update window** is a violation that goes in the friend's report (`monitoring_system/Run_Guard.py`; crashes and the PC shutting down are forgiven). To restart it for code changes or to rebuild `ActivityTracker.exe`: ask the user, then `python UPDATE_WINDOW.py start` (the tracker must be running, not in work mode; opening one is itself reported to the friend, so they should be rare), end the exe in Task Manager, and have it running again before the window ends. Code changes need a restart to take effect; whatever branch is checked out is what runs.

## Testing without touching real data

`ACTIVITY_TRACKER_DATA_DIR` (data/ + the log file) and `ACTIVITY_TRACKER_SECRETS_DIR` (the secrets folder) env vars redirect everything to scratch folders. Use them for any test run of the tracker, GUI, or work mode: learning mode writes into the allow list file, and work mode/goals write state and logs. A second tracker can't run next to the tray's (single-instance lock, port 7834), so test tracker-side code by calling it directly (e.g. `Run_Guard.judge_previous` with fake events, `Violations.send_due_report(send=..., push=...)`, `Library.submit_photo(check=...)`).

## Current scope: everything is local

The Pi server (`deprecated/server/`) and phone app (`deprecated/phone_app/`) are **paused**. Don't build on, fix, or wire new features into them unless asked. `monitoring_system/Api_Sync.py` still exists but stays inert without `client_config.json`; new features should work fully locally on Windows.

The phone is still reached one way: **Pushover push notifications** (`monitoring_system/Push_Notifier.py`), not the phone app. The friend is reached by a **Discord bot DM** (`monitoring_system/Discord_Notifier.py`): one combined report a day at 9 AM (or the first chance after, if the PC/tracker was down), built by `monitoring_system/Violations.py`. Every violation is pushed to the phone when it's recorded, and the report is pushed word for word when it's sent. While testing, the Discord messages go to the user, not the friend; `python monitoring_system/Discord_Notifier.py --test` sends "this is a test message sent during bug fixes".

Nothing may refer to a OneDrive location: the repo moved out of OneDrive (it's now `Documents/Work code/activity_tracker`). Build paths from `Config.REPO_DIR` / `Config.SECRETS_DIR`, never absolute paths.

## Secrets — never expose

All secret/personal files live in one folder outside the repo, two levels up from it: `<repo>/../../Secrets/` (= `Documents/Secrets/`; `Config.SECRETS_DIR`; overridable with `ACTIVITY_TRACKER_SECRETS_DIR`). Every file in it ends in `_SECRETS`. The whole folder is personal: never print, copy, or quote any file's values; inspect structure only (key names, counts).

1. **Goals are secret, on the level of API keys.** Long-term goals and subgoals (names, dates, what they're about, proof images, and `ai_prompt_goal_proof`, the prompt Claude checks subgoal proof with) live only in `Secrets/activity_tracker_goals_SECRETS.json` (`Config.GOALS_SECRETS_PATH`), read/written by `monitoring_system/Long_Term_Goals.py`. Code, comments, docs, logs, commit messages, test data and chat only ever say "long-term goal 1" / "subgoal N" — never the goal's subject or any word hinting at what kind of goal it is. Test data uses placeholders like "Example subgoal". The GUI may display the names at runtime. The friend's report doesn't name them either. (The v1.6 design doc names the goal; that's why `design_docs/` is gitignored — don't quote it.)
2. **Pushover credentials** (API token / user key) live in `Secrets/Push_Notification_SECRETS.txt`. Never copy them into code, comments, docs, logs, commit messages, or chat output. Code must read them from that file at runtime and degrade silently if it's missing.
3. **The Discord bot token + the friend's user id** live in `Secrets/activity_tracker_discord_info_SECRETS.txt` (`key=value` lines, no spaces: `bot_token`, `friend_snowflake_id`), read only by `monitoring_system/Discord_Notifier.py`. Same rules as the Pushover keys; log only HTTP status and Discord's numeric error codes, never request headers or URLs with the token.
4. **The Claude API key** lives in `Secrets/claude_api_key_SECRETS.txt` (`Config.CLAUDE_API_KEY_PATH`), read only by `monitoring_system/Claude_Vision.py`. Same rules.
5. **The work mode allow list** lives in `Secrets/activity_tracker_work_mode_allow_list_SECRETS.json`, read/written only by `monitoring_system/Work_Allow_List.py` (learning mode adds entries at runtime). Personal: don't print its entries; use placeholders like `example.com` in examples.
6. **The blocked-content list is treated like an API key.** It lives in `Secrets/activity_tracker_blocked_content_SECRETS.json`, outside the repo (format: `{"Blocked Content": {"<process or website>": "<display name>"}, "Notification Message": "<push text>"}`). The push notification text in that file is just as secret as the entries — the same rules below apply to it. Never write any app or website from that file into code, comments, docs, logs, commit messages, test data, or chat output — and don't open or print the file's values while working; inspect its structure only (keys, counts). When an example is needed, use an entry that is *not* blocked (e.g. a game or work app from `Categorizing_Items.json`) or a placeholder like `example.com`. Code must only ever reference the category by its key (`Config.BLOCKED_CATEGORY`) and load entries at runtime through `monitoring_system/Blocked_Content.py` (`load_blocked_items()`, path in `Config.BLOCKED_CONTENT_PATH`), degrading to an empty list if the file is missing.
   - Blocked content is **not** a section of `monitoring_system/data/Categorizing_Items.json` anymore; a `"Blocked Content"` key there is ignored. Don't move entries back into the repo.
   - **Exception:** the GUI may *display* blocked entries at runtime (e.g. monitoring rows highlighted with `COLOR_BLOCKED_BG` in `gui/app.py`) — that's data shown on screen, not text written into source.
   - `monitoring_system/data/` is gitignored; keep it that way.
