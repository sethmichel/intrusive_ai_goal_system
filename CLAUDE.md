# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A personal accountability system on Windows: tracks app/website usage, tracks goals, and shows both in a local GUI. Each subfolder has its own README; `monitoring_system/` also has its own CLAUDE.md.

- `monitoring_system/` — the activity tracker (foreground app + browser-extension URL → CSVs), blocking, and **work mode** (v1.5: allow-list-only blocking, inactivity/camera checks, work time log, daily work goals + friend alerts via a Discord bot DM). See `monitoring_system/CLAUDE.md`.
- `goal_system/` — goal tracking (`goals.py`).
- `gui/app.py` — local GUI (goals home, goal history, monitoring summaries, work goals; work mode button + today's work time in the top bar). Run via `RUN_GUI.py`.
- `computer_app/` — tray app (`launcher.py`) that runs the tracker in the background at login and opens the GUI. `build_exe.py` packages it as `ActivityTracker.exe` (a thin launcher that still runs the repo's `.py` files); `install_startup.ps1` installs shortcuts, or with `-Lockdown` the restart task.
- `RUN_ME.py` — runs the tracker in a terminal for testing (exits if the tray already runs it).
- `WORK_MODE.md` — user guide for work mode, the allow list, work goals, friend alerts, and turning on lockdown.
- `v1_design.md` — the v1.5 design. Its **actions** list is the source of truth where notes conflict; everything below "new V1 design" is old.
- `server/` (Pi API) and `phone_app/` (Expo) — **paused, see below**.

## Lockdown is off on purpose

v1.5 part 1 ("make it hard to turn off") is built as a skeleton but **not switched on** while the app is still changing: `Config.LOCKDOWN_ENABLED = False` (browser tamper checks only log) and the once-a-minute restart task is only installed by `install_startup.ps1 -Lockdown` (admin). Don't turn either on unless asked. (The tray icon has no right-click menu / Quit at all, lockdown or not: left-click opens the GUI, and the app is stopped by ending ActivityTracker.exe in Task Manager.) Likewise `Config.WORK_MODE_ENFORCE = False` keeps work mode in "learning" mode (records apps/sites into the allow list instead of blocking) until the user has pruned the list.

## Testing without touching real data

`ACTIVITY_TRACKER_DATA_DIR` (data/ + the log file) and `ACTIVITY_TRACKER_SECRETS_DIR` (the secrets folder) env vars redirect everything to scratch folders. Use them for any test run of the tracker, GUI, or work mode: learning mode writes into the allow list file, and work mode/goals write state and logs.

## Current scope: everything is local

The Pi server (`server/`) and phone app (`phone_app/`) are **paused**. Don't build on, fix, or wire new features into them unless asked. `monitoring_system/Api_Sync.py` still exists but stays inert without `client_config.json`; new features should work fully locally on Windows.

The phone is still reached one way: **Pushover push notifications** (`monitoring_system/Push_Notifier.py`), not the phone app. The friend is reached by a **Discord bot DM** (`monitoring_system/Discord_Notifier.py`), at most once a day, never queued.

Nothing may refer to a OneDrive location: the repo moved out of OneDrive (it's now `Documents/Work code/activity_tracker`). Build paths from `Config.REPO_DIR` / `Config.SECRETS_DIR`, never absolute paths.

## Secrets — never expose

All secret/personal files live in one folder outside the repo, two levels up from it: `<repo>/../../Secrets/` (= `Documents/Secrets/`; `Config.SECRETS_DIR`; overridable with `ACTIVITY_TRACKER_SECRETS_DIR`). Every file in it ends in `_SECRETS`. The whole folder is personal: never print, copy, or quote any file's values; inspect structure only (key names, counts).

1. **Pushover credentials** (API token / user key) live in `Secrets/Push_Notification_SECRETS.txt`. Never copy them into code, comments, docs, logs, commit messages, or chat output. Code must read them from that file at runtime and degrade silently if it's missing.
2. **The Discord bot token + the friend's user id** live in `Secrets/activity_tracker_discord_info_SECRETS.txt` (`key=value` lines, no spaces: `bot_token`, `friend_snowflake_id`), read only by `monitoring_system/Discord_Notifier.py`. Same rules as the Pushover keys; log only HTTP status and Discord's numeric error codes, never request headers or URLs with the token.
3. **The work mode allow list** lives in `Secrets/activity_tracker_work_mode_allow_list_SECRETS.json`, read/written only by `monitoring_system/Work_Allow_List.py` (learning mode adds entries at runtime). Personal: don't print its entries; use placeholders like `example.com` in examples.
4. **The blocked-content list is treated like an API key.** It lives in `Secrets/activity_tracker_blocked_content_SECRETS.json`, outside the repo (format: `{"Blocked Content": {"<process or website>": "<display name>"}, "Notification Message": "<push text>"}`). The push notification text in that file is just as secret as the entries — the same rules below apply to it. Never write any app or website from that file into code, comments, docs, logs, commit messages, test data, or chat output — and don't open or print the file's values while working; inspect its structure only (keys, counts). When an example is needed, use an entry that is *not* blocked (e.g. a game or work app from `Categorizing_Items.json`) or a placeholder like `example.com`. Code must only ever reference the category by its key (`Config.BLOCKED_CATEGORY`) and load entries at runtime through `monitoring_system/Blocked_Content.py` (`load_blocked_items()`, path in `Config.BLOCKED_CONTENT_PATH`), degrading to an empty list if the file is missing.
   - Blocked content is **not** a section of `monitoring_system/data/Categorizing_Items.json` anymore; a `"Blocked Content"` key there is ignored. Don't move entries back into the repo.
   - **Exception:** the GUI may *display* blocked entries at runtime (e.g. monitoring rows highlighted with `COLOR_BLOCKED_BG` in `gui/app.py`) — that's data shown on screen, not text written into source.
   - `monitoring_system/data/` is gitignored; keep it that way.
