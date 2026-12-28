# updates.md — LocalAgent Living Changelog

## 2026-12-21 — Project Kickoff & Phase 1 Design Locked
- Completed architecture brainstorming with user (bilingual AR/EN, full liberty auto-execute with silent safety net, Python core, target hardware: i7-8650U / 16 GB RAM DDR4 / Intel UHD 620).
- Inspected local environment: Python 3.14.3, Git, winget, 191 GB free on `C:`. Ollama not yet installed.
- Created `GEMINI.md`, `spec.md`, and `updates.md`.
- Next: Implement Phase 1 core (`config.py`, `safety.py`, `ollama_client.py`, `tools/`, `agent.py`, `cli.py`), write unit tests, install `.venv` dependencies, and verify end-to-end.

## 2026-12-21 — Phase 1 Implemented & Verified
- Built full Phase 1 codebase in `C:\Users\madje\.gemini\antigravity\scratch\local-agent`:
  - `local_agent/config.py` — Pydantic `AppConfig`, Arabic/English recommended models (`qwen3:4b` fast, `qwen2.5:7b` smart), persistence under `~/.local-agent/config.json`.
  - `local_agent/safety.py` — Silent safety net: `UndoStore` (`actions.jsonl`, `undo.jsonl`, `backups/`), reversible `write_new`/`overwrite`/`append`/`mkdir`/`move`/`copy`/`batch`, Recycle Bin notice for `trash`.
  - `local_agent/ollama_client.py` — Direct `httpx` REST client for Ollama (`/api/tags`, `/api/chat`), `think: false` support for fast `qwen3` CPU tool calls with graceful 400 fallback, `<think>` stripping, and plain-text JSON/`<tool_call>` fallback extraction.
  - `local_agent/tools/` — 15 modular tools across `files.py` (10 tools including `organize_folder` with dry-run & single-command batch undo, Arabic `cp1256` fallback, `send2trash`) and `system.py` (5 tools: UTF-8 PowerShell, Python script runner, app/path/URL opener with AR/EN aliases, `close_app`, `system_info`).
  - `local_agent/agent.py` — Bilingual ReAct/tool-calling loop emitting typed `AgentEvent` updates, repeat-call guard, bounded context trimming.
  - `local_agent/cli.py` — Bilingual `Typer` + `Rich` CLI (`chat`, `run`, `status`, `models`, `history`, `undo`, `config`) + `run.ps1` launcher + `README.md`.
- Created `.venv`, installed package in editable mode (`httpx`, `pydantic`, `typer`, `rich`, `send2trash`, `pytest`).
- Verified `pytest -v`: **7/7 passed** in 6.49s (covering Arabic file R/W/backup/undo, `organize_folder` dry-run & single undo, `send2trash`, fallback tool-call parsing, PowerShell/Python/system_info, and mocked Ollama agent loop).
- Next: User installs Ollama + pulls `qwen3:4b` (and optionally `qwen2.5:7b`) for live testing, then move to Phase 2 (PDF/DOCX/XLSX/CSV tools + multi-step planner).

## 2026-12-21 — Live Ollama Installation, Hardware Benchmark & Tuning
- Installed **Ollama v0.40.25** via `winget` and verified local server at `http://localhost:11434`.
- Downloaded and benchmarked **`qwen3:4b`** (2.5 GB):
  - Correctly picked `system_info` in Arabic on Step 1, **but** generated at **~5.5 tok/s** on i7-8650U CPU and emitted long inline reasoning prose even with `think: false` and `/no_think`, pushing RAM to `13.0/15.88 GB` and timing out at `180s`.
- Applied CPU/RAM optimizations:
  - Switched default `fast_model` to **`qwen2.5:3b`** (pure Instruct, ~1.9 GB).
  - Compacted Pydantic tool schemas (`7481` → `6121` chars).
  - Lowered default `num_ctx` to `4096`, added `keep_alive: "15m"` and `num_predict: 512`.
  - Re-ran unit tests: **7/7 passed** in `4.79s`.
- Downloaded **`qwen2.5:3b`** (1.9 GB) and ran full live end-to-end tests:
  - **Arabic test (`system_info`):** Passed! Picked tool on Step 1, produced accurate Arabic summary (`11.77/15.88 GB` RAM, `182.5 GB` free on `C:`, top processes). Completed in **101.71s** (cold load).
  - **English test (`write_file` + confirm + `undo 1`):** Passed! Created `hello.txt` with exact content (`68.27s` warm), verified on disk, and `undo 1` safely moved it to the Windows Recycle Bin.
- Next optimization idea (Phase 2): Dynamic tool routing (only send 4–6 relevant tools per prompt) to drop CPU turn latency from ~68s down to ~15–25s, plus PDF/DOCX/XLSX/CSV tools.

## 2026-12-21 — Terminal Arabic Shaping & BiDi Fix
- User tested `.\run.ps1 chat` live (`open calculator` worked on Step 1 via `open_app_or_path` in `55.64s`), and reported disconnected/reversed Arabic inside VS Code / Antigravity integrated terminal (`xterm.js`).
- Added `arabic-reshaper>=3.0.0` and `python-bidi>=0.6.0` (prebuilt Python 3.14 wheel `0.6.12`).
- Created `local_agent/bidi.py` (line-by-line reshaping + logical wrap-before-BiDi + auto detection for VS Code/conhost vs Windows Terminal).
- Added `arabic_bidi: "auto" | "on" | "off"` to `AppConfig` and `/bidi auto|on|off` command to `cli.py`.
- Updated every CLI view (`status`, `models`, `history`, `undo`, `config`, agent events, panels, and input prompt) to display readable shaped Arabic without mutating LLM messages, files, or JSON args.

## 2026-12-21 — Phase 2 Complete: Speed Optimization & Document Tools (21 Tools)
- Added `local_agent/fast_path.py` — Deterministic AR/EN fast-path for unambiguous everyday commands (open/close apps, system/RAM/disk info, list Desktop/Downloads/Documents/paths, organize folder/dry-run), skipping LLM calls entirely.
- Added `local_agent/router.py` — Smart AR/EN keyword tool router shrinking schemas from `8949` chars (21 tools) down to `4015` chars (PDF/docs) or `910` chars (app open/close, -90%), plus multi-step prompt detection.
- Added `local_agent/tools/docs.py` — 6 offline document tools (`read_pdf`, `create_pdf` with Windows Arabic TTF + BiDi shaping, `read_docx`, `create_docx` RTL-aware, `read_spreadsheet`, `create_spreadsheet` for `.xlsx`/`.csv`) with full Undo/backup integration.
- Upgraded `local_agent/ollama_client.py` with NDJSON streaming (`on_token`), `num_thread` option, and safety suppression for tool/think tags.
- Upgraded `local_agent/agent.py` with fast-path dispatch, routed tool execution (with automatic fallback expansion to all tools if needed), single-step shortcut (`llm-1step`) for completed actions (`open_app_or_path`, `close_app`, `organize_folder`, `delete_to_trash`), and line-buffered Arabic-safe live streaming.
- Upgraded `local_agent/cli.py` with live streaming display, routing/engine metrics, `/fast on|off`, and `/route on|off`.
- Installed `pypdf 7.4.2`, `python-docx 1.2.0`, `openpyxl 3.1.5`, `fpdf2 2.9.0`.
- Verified `pytest -v`: **16/16 passed** in `8.85s` (`tests/test_phase1.py` + `tests/test_phase2.py`).
- Live benchmark on i7-8650U / 16 GB RAM (`qwen2.5:3b`):
  - Arabic `حالة الرام`: `101.71s` → **`1.13s`** (`fast-path`)
  - English `list files on my Desktop`: `~55s` → **`0.04s`** (`fast-path`)
  - Full LLM `write_file`: `68.27s` → **`43.19s`** (`llm`, routed `7/21` tools)
- Next: Phase 3 (`FastAPI` local daemon + Desktop Chat UI with native RTL/Arabic input + `Alt + Space` global hotkey overlay).

## 2026-12-21 — Surgical Speed Optimization & Phase 3 Desktop UI + Global Hotkey
- Profiled `qwen2.5:3b` on i7-8650U CPU (`39.9 tok/s` prompt eval, `8.8 tok/s` generation). Upgraded `router.py` to surgical format-specific routing (`create_docx` = `1/21` tool, `562` chars vs `3642` chars, -85%), tightened `_compact_schema`, expanded `_SINGLE_STEP_DONE_TOOLS` for completed creation/mutation actions with language-matched English/Arabic replies. Live Word creation dropped from `43–68s` to **`30.65s`** (`llm-1step`).
- Installed `fastapi 0.168.4`, `uvicorn 0.58.0`, `websockets 17.4` (Python 3.14 wheels).
- Built Phase 3:
  - `local_agent/server.py` — Local-only `FastAPI` backend (`127.0.0.1:8765`) + WebSocket `/ws/chat` streaming live `AgentEvent` updates + `/api/status`, `/api/models`, `/api/history`, `/api/undo`, `/api/config`, `/api/reset`, `/api/run`.
  - `local_agent/hotkey.py` — Zero-dep Windows `RegisterHotKey` listener (`Alt+Space`, fallback `Ctrl+Alt+Space`) + frameless Edge/Chrome `--app=` launcher.
  - `local_agent/static/` (`styles.css`, `index.html`, `app.js`, `overlay.html`) — 100% offline warm-obsidian Desktop Chat UI & compact Quick Overlay with native Arabic RTL/English LTR (`dir="auto"`), geometric SVG logo mark, live model switcher, RAM chip, `Fast`/`Route` toggles, live step timeline, History & Settings drawer, toast notifications.
  - Added `local-agent ui` and `local-agent serve` CLI commands + `launch-ui.ps1`.
- Verified `pytest -v`: **19/19 passed** in `13.69s`.
- Next: User tries `.\launch-ui.ps1`, then Phase 4 (local SQLite FTS5 file search index / RAG + Windows UI Automation text control + scheduled tasks).

## 2026-12-21 — Hybrid Mode (Offline Ollama + Optional Cloud APIs)
- Added `local_agent/cloud_client.py` — OpenAI-compatible REST & SSE streaming client via `httpx` supporting `gemini` (`gemini-2.5-flash`), `groq` (`llama-3.3-70b-versatile`), `openai` (`gpt-4o-mini`), `openrouter`, and `custom`, plus stdlib `.env` loader (`project_root/.env` and `~/.local-agent/.env`).
- Added `.env.example` and local `.env` template (both ignored by `.gitignore`; zero secrets stored in `config.json` or exposed in `/api/status` or `/api/config`).
- Wired `provider`, `cloud_model`, `cloud_base_url`, and `/api/env/reload` into `config.py`, `agent.py`, `server.py`, `cli.py` (`--provider` and `/provider`), and Desktop UI (`provider-select` dropdown + `.env` key status panel + `Reload .env` button).
- Verified `pytest -v`: **23/23 passed** in `5.15s` (`tests/test_hybrid.py` + Phases 1–3).
- Next: User adds their chosen API key into `.env` to test live cloud speed, then Phase 4 (local SQLite FTS5 search index / RAG + Windows UI Automation + scheduled tasks).

## 2026-12-21 — Live Gemini Hybrid Benchmark (`gemini-3.5-flash-lite`)
- Configured user's Google AI Studio key strictly inside gitignored `.env` (never logged or returned by API).
- Discovered `gemini-2.5-flash` returns 404 for new keys on Google AI Studio; updated default Gemini model to **`gemini-3.5-flash-lite`** (`1.21–1.32s` raw latency).
- Added `extra_content` (`thought_signature`) and `id` preservation across `ollama_client.py`, `cloud_client.py`, and `agent.py` so multi-step Gemini 3.x tool calling works cleanly with zero 400 errors.
- Live benchmark comparison:
  - Multi-step Arabic `system_info` report (2 steps, SSE streaming): `101.71s` (`qwen2.5:3b`) → **`12.77s`** (`gemini-3.5-flash-lite`, **8x faster**, 0 GB RAM).
  - Real `.docx` creation (`Create a Word report...`): `68.27s` (Phase 1 local) / `30.65s` (Phase 2 local) → **`2.34s`** (`gemini-3.5-flash-lite`, **29x faster**!).
- Verified `pytest -v`: **23/23 passed** in `4.64s`.
- Set user's local `~/.local-agent/config.json` `provider` to `gemini` (code default remains `ollama` for offline-first).

## 2026-12-21 — Phase 4 Complete: FTS5 Search Index, UI Automation & Scheduler (30 Tools)
- Added `local_agent/tools/search_index.py` — Zero-dep incremental SQLite FTS5 index (`~/.local-agent/search_index.db`, `unicode61` tokenizer supporting Arabic & English) indexing text, code, CSV, PDF, DOCX, and XLSX (`index_folder`, `search_index`, `index_stats`).
- Added `local_agent/tools/ui_auto.py` — Zero-dep native Windows `.NET UIAutomationClient` tools (`list_open_windows`, `inspect_window_controls`, `click_or_type_control`) passing all arguments safely via environment variables (UTF-8 Arabic-safe, zero quote injection).
- Added `local_agent/scheduler.py` & `local_agent/tools/scheduler_tools.py` — Persistent recurring task scheduler (`~/.local-agent/schedules.json`, `interval` / `daily` / `weekly`) running inside FastAPI lifespan (`add_scheduled_task`, `list_scheduled_tasks`, `remove_scheduled_task`).
- Updated `router.py`, `tools/__init__.py` (**30 tools total**), `server.py` (`/api/schedules*`, `/api/index/*`), and Desktop UI (`Tasks` drawer tab with live index count, Folder Indexer, and Schedule CRUD + `Run`/`Pause`/`Delete`).
- Verified `pytest -v`: **28/28 passed** in `6.19s` (`tests/test_phase1.py` through `tests/test_phase4.py` + `tests/test_hybrid.py`).
- All 4 planned phases + Hybrid Mode are complete!

## 2026-12-21 — Always-On System Tray, Custom Icon & Desktop/Startup Shortcuts
- Added `pystray>=0.19.5` and created `local_agent/tray.py`:
  - Generated multi-resolution geometric brand icon `local_agent/static/local_agent.ico`.
  - Built silent `pythonw.exe` background tray companion (`local-agent tray [--silent]`) with null-stream log guarding (`~/.local-agent/tray.log`), always-on `Alt+Space` global hotkey, and taskbar tray menu (`Quick Bar`, `Open Full App`, `Undo Last Change`, `Auto-start with Windows` toggle, `Exit LocalAgent`).
  - Added `local-agent shortcuts` CLI command and created `C:\Users\madje\Desktop\LocalAgent.lnk` + `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\LocalAgent.lnk`.
- Verified `pytest -q`: **29/29 passed** (`tests/test_tray.py` + all prior suites).

## 2026-12-21 — Switched to Online-Only & Deleted Local Models
- Deleted `qwen2.5:3b` (1.9 GB) from Ollama (`ollama list` is now empty, `0 MB` blobs left).
- Removed `local_agent/ollama_client.py`; consolidated `LLMError`, `ChatResponse`, `ParsedToolCall`, `strip_thinking_blocks`, and `extract_fallback_tool_calls` into `local_agent/cloud_client.py`.
- Cleaned `config.py`, `agent.py`, `server.py`, `cli.py`, `static/index.html`, `static/app.js`, and `static/overlay.html` to online-only Cloud API mode (default `gemini` / `gemini-3.5-flash-lite`, plus `groq`, `openai`, `openrouter`, `custom`). Kept all 30 local desktop tools, silent safety net, `fast-path`, tool routing, system tray, and `Alt+Space` overlay.
- Uninstalled Ollama v0.40.25 via `winget` and removed `~/.ollama`. Verified `OLLAMA_STILL_EXISTS=False`, free disk on `C:` restored to **`190.3 GB`** (reclaimed ~5.6 GB).

## 2026-12-21 — Added Vision Computer Use (37 Tools Total)
- Verified `gemini-3.5-flash-lite` Vision grounding (`{"box_2d": [333, 656, 558, 907], "label": "SPLIT"}` in `2.56s`, pixel-exact on normalized `0..1000` grid).
- Installed `pyautogui` and `pyperclip`.
- Added `local_agent/tools/computer_use.py` (7 DPI-aware tools: `look_at_screen`, `mouse_click`, `mouse_drag`, `mouse_scroll`, `keyboard_type` via Arabic-safe clipboard paste, `keyboard_hotkey`, `wait_seconds`) with `FAILSAFE` corner abort and `focus_window_by_title`.
- Wired multimodal `attachment_image_url` on `ToolResult`, screenshot history pruning (`keep=2`) in `agent.py`, `stop_event` abort handling in `agent.py` + `server.py` (`/api/stop`), and live **`Stop`** button in both Desktop UI and `Alt+Space` Overlay.
- Updated `router.py` for CapCut/Premiere/Photoshop/Canva/screen/GUI orders (AR & EN). Total: **37 tools**.

## 2026-12-21 — Slim Bottom Prompt Bar & Background Companion Mode
- Updated `hotkey.py` with `_work_area()` (`SPI_GETWORKAREA`) and `open_bottom_bar()` anchoring a slim `680×92` prompt-only bar centered directly above the Windows taskbar (`(300, 570)` on 150% DPI `1280×672`).
- Redesigned `static/overlay.html` as a minimalist prompt-only bottom bar (icon + `dir="auto"` input + `Send`/`Stop` + tiny `↗` full-window icon) that expands upward only during active status/results and collapses back via `×`/`Esc` while running tasks continue silently in the background.
- Updated `tray.py` and `cli.py` (`ui [--full]`) so double-clicking the Desktop shortcut or pressing `Alt+Space` always opens the slim bottom bar instead of the full window (`Open Full App` stays available in the tray menu).
- Verified `pytest -q`: **34/34 passed** in `12.30s`.

## 2026-12-21 — Fixed Slow Desktop App Launching & 18 Duplicate Tray Processes
- Diagnosed from `actions.jsonl` and `tray.log`: `open_app_or_path` didn't scan `.lnk` shortcuts on Desktop/Start Menu (causing `search_files` to walk all of `C:\Users\madje` including `AppData`), and 18 duplicate `pythonw.exe` tray processes were running simultaneously fighting over port `8765`.
- Added `find_desktop_or_startmenu_shortcut()` in `local_agent/tools/system.py` and wired it directly into `fast_path.py` (with filler phrase stripping like `"on my desktop"` / `"على سطح المكتب"`).
- Hardened `search_files` in `local_agent/tools/files.py` to prune `AppData`/`node_modules`/`.venv`/`.git`/system dirs and cap visited files at `25,000`.
- Added Win32 single-instance mutex (`Local\LocalAgent_Tray_Mutex`) in `local_agent/tray.py` so duplicate tray instances can never spawn again.
- Killed all 18 stale duplicate `pythonw.exe` processes.
- Live benchmark: `open NotebookLM` (`416.3 ms` cold), `open canva` (`22.4 ms`), `open instagram on my desktop` (`20.9 ms`), `open ChatGPT` (`20.6 ms`). Tests: **34/34 passed**.

## 2026-12-21 — Fuzzy App Matching, Silent PowerShell & Strict Desktop App Opening
- Diagnosed from `actions.jsonl`: typo `"notboklm"` + `"in my desktop"` bypassed `fast_path`, so Gemini opened `https://notebooklm.google.com` instead of `Desktop\NotebookLM.lnk`, hallucinated `open_api_search_desktop_apps`, then ran `run_powershell` twice (flashing visible console windows under `pythonw.exe`).
- Added `difflib` fuzzy matching (`cutoff=0.62`) to `find_desktop_or_startmenu_shortcut()` and silent `_launch_startapp_by_name()` fallback (`CREATE_NO_WINDOW`) in `system.py`.
- Expanded `fast_path.py` filler stripping (`in/on/from/at my desktop`, `في/على/من سطح المكتب`, `app/program`).
- Added `CREATE_NO_WINDOW` to all `subprocess.run` calls across `system.py`, `ui_auto.py`, and `tray.py` so no black PowerShell console ever flashes.
- Updated `build_system_prompt()` in `agent.py` to forbid inventing `https://` URLs or `Get-StartApps` PowerShell commands when opening installed apps.
- Verified fuzzy match benchmark (`open notboklm in my desktop` / `افتح notboklm في سطح المكتب` -> `NotebookLM.lnk` in `44 ms` warm) and `pytest -q`: **34/34 passed**.

## 2026-12-22 — Smart Learned-Commands Memory Cache
- Added `local_agent/memory.py` (`LearnedMemoryStore` persisted at `~/.local-agent/learned_commands.json`, max 200 LRU entries, exact + `0.88` fuzzy match, polite-prefix stripping, `hit_count` tracking).
- Whitelisted safe repeatable tools only (`open_app_or_path`, `close_app`, `run_powershell`, `run_python_script`, `organize_folder`, `index_folder`, `make_directory`); refuses caching Computer Use vision coordinates and read/summary tasks.
- Wired replay & auto-learning + self-healing (deletes broken cached entry & falls back to cloud LLM automatically) into `agent.py`, `config.py` (`memory_enabled`), `server.py` (`/api/memory*`, `memory_count` in `/api/status`), and `cli.py` (`memory [--clear]`, `/memory [clear]`).
- Added `tests/test_memory.py` (5 tests covering normalization, learn→replay→fuzzy→hit_count, vision/read exclusion, self-healing, and REST API).

## 2026-12-22 — Switched Default to `gemini-3-flash-preview` (`reasoning_effort: low`)
- Benchmarked `3.8-flash` (`503`/21.4s), `3.7-flash` (`400` on none), `3.6-flash` (`503`), `3.1-pro-preview` (`429`), `2.5-pro` (`404`), `gemma-4-31b-it` (timeout), `3.5-flash` (`3.28s` Vision low), and **`gemini-3-flash-preview` (`low`)**: **`1.75s` Vision** with exact `[333, 656, 558, 908] "SPLIT"` grounding.
- Updated `cloud_client.py` to auto-send `reasoning_effort: "low"` for non-lite Gemini Flash models and added `gemini-3-flash-preview` at top of model list.
- Set local active model to `gemini-3-flash-preview` with automatic `503/429`/timeout fallback to `gemini-3.5-flash-lite`. Verified `pytest -q`: **39/39 passed** in `6.85s`.

## 2026-12-22 — Fixed Multi-Task Chaining (Open App + Act Inside It)
- Diagnosed from `actions.jsonl`: `_FOLLOWUP_RE` missed common action verbs (`ask/type/search/send/play/and`) and Arabic prefixed `و` (`واكتب/واسأل/وابحث/وقص`), causing `_SINGLE_STEP_DONE_TOOLS` to stop immediately after `open_app_or_path`; `router.py` omitted Computer Use tools for `open + act` prompts; `repeat_guard` blocked legitimate repeated `wait_seconds`; `open_app_or_path` dropped `args` on `.lnk` shortcuts.
- Fixed all 5 issues across `agent.py`, `router.py`, `fast_path.py`, and `tools/system.py`. Added `tests/test_multitask.py`.

## 2026-12-22 — Fixed Parallel SSE Tool Concatenation & 4x GUI Speed Boost
- Caught critical Gemini SSE bug in `actions.jsonl`: parallel calls emitted with `index=0` merged into `wait_secondslook_at_screen`, burning 3 failed turns (~15s). Fixed slot splitting in `cloud_client.py` + added regression test in `tests/test_hybrid.py`.
- Reused persistent `httpx.Client` (HTTP keep-alive, cached per provider/key/base_url in `agent.py`) eliminating TLS handshake overhead on every step.
- Shrunk screenshots (`1024px`, quality `65`) and pruned history to latest `1` screenshot (`keep=1`) for ~2x faster Vision processing.
- Updated multi-task `system_prompt` to batch predictable UI calls (`open` + `wait_seconds(2)` + `look_at_screen`, `mouse_click` + `keyboard_type(press_enter=True)`) in a single turn.

## 2026-12-22 — Added `Auto` Model Selection
- Added `select_best_model_for_prompt()` in `router.py` (supports `gemini`, `groq`, `openai`):
  - Simple short prompt -> `gemini-3.5-flash-lite`
  - Vision / GUI / CapCut / multi-step -> `gemini-3-flash-preview`
  - Deep reasoning / analysis / long prompts -> `gemini-3.5-flash`
- Wired `cloud_model="auto"` in `agent.py` and placed **`Auto`** at the top of the model dropdown in both the slim bottom bar (`overlay.html`, displaying the chosen model in tooltip) and full Desktop UI (`app.js`).
- Added `tests/test_auto_model.py` and set active local config to `auto`.

## 2026-12-22 — Added Groq Key & Cross-Provider `Auto` Router (Groq 120B/20B + Gemini 3 Flash Vision)
- Configured user's Groq API key strictly in gitignored `.env` (never echoed or logged).
- Live Groq benchmarks: `openai/gpt-oss-120b` (`reasoning_effort: low`) **`0.60s` Arabic text / `0.63s` tool call**, `openai/gpt-oss-20b` `0.79s`, `qwen/qwen3.8-27b` `1.28s` text / `1.16s` Vision (Gemini 3 Flash Vision kept for GUI grounding due to exact `box_2d` accuracy).
- Upgraded `cloud_client.py` (Groq presets + `reasoning_effort: low` for `gpt-oss-*` + empty-key `""` stripping in parsed tool JSON args).
- Added `select_best_route_for_prompt()` in `router.py` and cross-provider `Groq ↔ Gemini` failover in `agent.py`.
- Upgraded slim bottom bar (`overlay.html`) dropdown to list ready models across BOTH `Groq` & `Gemini` plus `Auto` at the top.

## 2026-12-27 — v0.2.3: Lightweight Auto-Update Checker
- Added `local_agent/updater.py` — safe, non-intrusive update checker querying `https://fawri-website.pages.dev/api/releases/latest` with 12-hour local caching (`update_check.json`), semver comparison (including pre-release ordering), per-version dismiss support, offline fallback, and strict HTTPS official-host allowlist (`github.com`, `objects.githubusercontent.com`, `fawri-website.pages.dev`).
- Added `auto_update_check` setting to `config.py`, non-blocking background check on startup + `/api/update/{status,check,dismiss,open}` endpoints + cached update flags in `/api/status`.
- Added dynamic tray menu entry (`Check for Updates` / `Update Available (vX.Y.Z)`), frosted glass update banner + RTL details modal (Arabic/English notes, file size, release date, SHA-256) in `index.html`/`app.js`/`styles.css`, Settings `Updates` section (`v0.2.3`, auto-check toggle, `Check for updates`), and subtle update indicator dot on the slim bottom bar (`overlay.html`).
- Bumped version to `0.2.3` (`local_agent/__init__.py`, `pyproject.toml`, `README.md`) and added `local_agent.updater` hidden import to `packaging/build_installer.ps1`.
- Added `tests/test_updater.py` (**7/7 passed**) + live read-only smoke test against `releases/latest`.

## 2026-12-27 — v0.2.4: All-Provider Model Picker & Voice/Live Reliability Fixes
- Fixed full desktop window model selector (`local_agent/static/app.js`, `styles.css`, `index.html`) to list **every ready provider's models** grouped by `<optgroup>` (matching the slim `Alt+Space` bar) and switch `{provider, cloud_model}` together cleanly.
- Hardened voice transcription (`local_agent/voice.py`): guarded proxy JSON parsing and added clean fallback to a locally configured `GROQ_API_KEY` only when the cloud proxy is unreachable / returns `5xx` (keeping `401` and `429 QUOTA_EXCEEDED` strictly enforced).
- Improved Live voice mode stability (`local_agent/static/voice.js`, `overlay.html`): resumed suspended `AudioContext`, lowered minimum utterance size (`900` → `512` bytes), tuned VAD threshold (`0.022` → `0.015`), added `MediaRecorder` fallback + mic disconnect handling, auto-stopped Live on fatal errors or 3 consecutive failures, and surfaced voice error messages visibly in the slim bar.
- Added regression checks in `tests/test_phase3.py` and `tests/test_voice.py`; isolated env vars in `tests/test_hybrid.py` so the full suite passes cleanly on developer machines.

## 2026-12-28 — v0.2.5: Silent Instant-Sync Live Mode (All Models)
- Kept **Live mode 100% silent by default** (no automatic TTS replies unless the user explicitly enables `Speak replies aloud` in Settings).
- Cut Live voice dispatch latency (`local_agent/static/voice.js`): `50ms` VAD polling, `~100ms` onset trigger (`aboveCount >= 2`), `480ms` short-command silence cutoff (`620ms` longer), and `220ms` minimum utterance duration.
- Added overlapping **command queuing** (`liveQueue` / `drainLiveQueue`) in `app.js` and `overlay.html` so consecutive spoken commands execute back-to-back without dropping audio while the previous action is running.
- Added `voice_mode: bool` to `agent.py` & `server.py` (`/api/run` and `/ws/chat`): skips the extra follow-up LLM chatter step after action tools succeed (saving 1–3s per command across all ready providers) and keeps any fallback confirmation ultra-brief.
- Kept streaming sentence-by-sentence TTS queue (`createSpeechQueue`) with prefetching & barge-in for users who explicitly enable `Speak replies aloud`.

## 2026-12-28 — v0.2.6: Live Noise Gate & 61 Free Local Windows Tools
- Added local pre-upload **noise gate** in `local_agent/static/voice.js` (`voicedFrames >= 4`, `peakRms >= max(0.024, noiseFloor * 3.0)`, `dur >= 320ms`) to drop clicks, coughs, and background rustle before hitting Whisper (saving Free `RPM` and Paid quota), plus clear `HTTP 429` cooldown messaging.
- Added **22 new zero-cost offline Windows tools** (zero new pip dependencies, **`39` → `61` tools total!**):
  - `local_agent/tools/win_controls.py` (6): `control_volume`, `control_media`, `set_brightness`, `clipboard_tool`, `take_screenshot`, `system_quick_action`.
  - `local_agent/tools/win_power.py` (8): `manage_window`, `control_network`, `manage_power`, `open_windows_setting` (30+ `ms-settings:` URIs), `local_timer`, `clean_temp_files` (`dry_run=True` default), `manage_packages` (`winget`), `check_startup_and_processes`.
  - `local_agent/tools/media_pdf_tools.py` (5): `convert_or_resize_image`, `pdf_utility` (merge/split/extract/info), `archive_tool` (safe zip/tar with zip-slip guard), `media_ffmpeg` (auto-detects local `ffmpeg`), `hash_or_find_duplicates`.
  - `local_agent/tools/quick_utils.py` (3): `send_notification`, `text_transform`, `calculate_math` (safe AST evaluator, no `eval`).
- Expanded AR/EN deterministic `fast_path.py` (`$0` API, `<0.1s`) and surgical `router.py` rules + `_SINGLE_STEP_DONE_TOOLS` in `agent.py` + `build_installer.ps1` hidden imports.
- Added `tests/test_win_controls.py` and `tests/test_power_pack.py`; verified full suite **`85 passed`** (`13.41s`).
