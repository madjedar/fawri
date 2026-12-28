# GEMINI.md — Fawri (`local-agent`) Project Brain

## Thesis
**Fawri (`local-agent`, v0.2.6)** is a bilingual (Arabic + English) Windows desktop AI assistant. It uses an online cloud LLM brain (Fawri Cloud Beta session via invite code & email, plus optional direct OpenAI-compatible providers for developers) while executing all **61 desktop tools locally on the PC** with a silent safety net (Windows Recycle Bin, file backups, Undo log, and execution history).

## Tech Stack
- **Language:** Python 3.14+ (`.venv` local virtual environment; standalone `Fawri.exe` via PyInstaller + NSIS installer)
- **LLM Brain (Online-Only):** OpenAI-compatible REST & SSE client (`local_agent/cloud_client.py`) via `httpx`
  - **End-User Beta Mode:** `fawri_cloud` (invite code + email, stores only a revocable session token in `cloud_session.json`; zero `.env` or API keys bundled)
  - **Developer Direct Providers:** `gemini` (`gemini-3.5-flash-lite` default), `groq`, `openai`, `openrouter`, `custom` (via gitignored `.env`)
  - Local Ollama runtime was removed on `2026-12-21`.
- **Voice (`local_agent/voice.py`):** Push-to-talk Mic & Live voice mode routed through Fawri Cloud or Groq Whisper STT, plus Edge Neural / browser TTS replies.
- **Validation & Schemas:** `pydantic` v2 (strict tool input validation + JSON Schema export)
- **CLI:** `typer` + `rich` + `arabic-reshaper` + `python-bidi`
- **Desktop Backend & UI:** `FastAPI` localhost server (`127.0.0.1:8765`), WebSocket `/ws/chat`, frameless Edge/Chrome `--app=` launcher (`hotkey.py`), always-on system tray (`tray.py`), slim bottom bar (`Alt+Space` / `Ctrl+Alt+Space`) and full frosted glass UI (`static/`).
- **Auto-Updater (`local_agent/updater.py`):** Non-blocking background update checker querying `https://fawri-website.pages.dev/api/releases/latest` every 12h (cached locally in `update_check.json`), semver comparison, per-version dismiss, strict HTTPS official-host allowlist (`github.com`, `objects.githubusercontent.com`, `fawri-website.pages.dev`), tray action, UI banner, and RTL release notes modal.
- **Safety Layer:** `send2trash` (Windows Recycle Bin) + JSONL Undo/History logs + overwrite backups.
- **Built-in Capabilities (61 local tools + Fast-Path + Learned Memory):**
  - File management & smart organizer (`files.py`)
  - System commands, app/shortcut fuzzy launcher & info (`system.py`)
  - Document automation: PDF, DOCX, XLSX, CSV (`docs.py`)
  - Incremental local SQLite FTS5 search index (`search_index.py`)
  - Native Windows `.NET UIAutomationClient` text-tree control (`ui_auto.py`)
  - Persistent recurring task scheduler (`scheduler.py`, `scheduler_tools.py`)
  - DPI-aware Vision Computer Use (`computer_use.py`)
  - PC diagnostics (`pc_diagnostics.py`)
  - Zero-cost Windows controls: volume, media, brightness, clipboard, screenshot, quick actions (`win_controls.py`)
  - Power-user controls: window snap/max/min, network/DNS/Wi-Fi, power plans, Settings URIs, timers, temp cleanup, `winget`, startup & ports (`win_power.py`)
  - Offline media/PDF/archives/duplicates: Pillow image convert/resize, PDF merge/split/extract, safe zip/tar, local `ffmpeg`, SHA-256/duplicates (`media_pdf_tools.py`)
  - Offline quick utils: toast notifications, text transforms, safe AST math calculator (`quick_utils.py`)

## Desktop UI Design Tokens (Locked — Liquid Frosted Pearl-Silver Glass)
- Background gradient: `#697f8d` → `#98aab6` → `#cfd8df` → `#e9eff3`
- Glass surfaces: `--glass-bg: rgba(255, 255, 255, 0.42)` | `--glass-strong: rgba(248, 251, 253, 0.72)` | `--glass-card: rgba(255, 255, 255, 0.56)`
- Text: `--ink: #111c24` | `--ink-muted: #425461` | `--ink-dim: #5d707d`
- Primary CTA pill: `--cta-bg: #122027` | `--cta-ink: #f4f8fa`
- Accents: `--ice: #67d7e6` | `--ice-deep: #1e8ea0` | `--amber: #b45309` | `--danger: #b91c1c`
- Font stack: `-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Segoe UI Variable", "Segoe UI", "Noto Sans Arabic", system-ui, sans-serif` (native RTL/LTR via `dir="auto"`, zero external CDNs)

## Folder Conventions
```text
local-agent/
├── GEMINI.md                  # Master architecture & rules (this file)
├── README.md                  # Public overview & installer build guide
├── CODE_SIGNING_POLICY.md     # Release signing & privacy policy
├── LICENSE                    # MIT License
├── updates.md                 # Chronological living changelog
├── pyproject.toml             # Package metadata & `local-agent` entry point
├── fawri_launcher.py          # PyInstaller desktop launcher entry point
├── packaging/                 # build_installer.ps1 & NSIS installer.nsi
├── .github/workflows/         # windows-build.yml (CI installer build)
├── local_agent/
│   ├── __init__.py            # __version__ ("0.2.6")
│   ├── __main__.py            # python -m local_agent
│   ├── agent.py               # Bilingual ReAct/tool-calling loop + event emitter
│   ├── bidi.py                # Terminal Arabic shaping & BiDi helper
│   ├── cli.py                 # Typer + Rich bilingual CLI
│   ├── cloud_client.py        # Fawri Cloud session + OpenAI-compatible SSE client
│   ├── config.py              # Pydantic config (~/.local-agent/config.json)
│   ├── fast_path.py           # Zero-cost local command fast-path dispatcher
│   ├── hotkey.py              # Windows RegisterHotKey & frameless app windows
│   ├── memory.py              # Learned repeatable command memory cache
│   ├── router.py              # Surgical tool & auto-model router
│   ├── safety.py              # Silent safety net: UndoStore, backups, action log
│   ├── scheduler.py           # Persistent recurring task scheduler
│   ├── server.py              # Local FastAPI + WebSocket backend (127.0.0.1:8765)
│   ├── tray.py                # Always-on Windows system tray companion
│   ├── updater.py             # Lightweight HTTPS-allowlisted auto-update checker
│   ├── voice.py               # Cloud/Groq Whisper STT + Edge/browser TTS
│   ├── static/                # Offline frosted glass UI, overlay bar & brand icon
│   └── tools/                 # 61 local tools across 12 modular tool files
└── tests/                     # Unit & API tests across all phases and features
```

## Non-Negotiable Rules
1. **Local Execution, Zero Secret Bundling:** All 61 tools run strictly on the user's PC. Never bundle `.env` files, API keys, or credentials inside installers or expose tokens via `/api/status`, `/api/config`, or UI modals.
2. **All-Liberty Execution with Silent Safety Net:** Execute tool calls automatically while always:
   - Moving deletions to Windows Recycle Bin (`send2trash`), never permanent delete in dedicated tools.
   - Snapshotting overwritten files into `~/.local-agent/backups/` before overwriting/appending.
   - Logging mutations to `~/.local-agent/history/undo.jsonl` and tool calls to `~/.local-agent/history/actions.jsonl`.
3. **Bilingual First (Arabic + English):**
   - Configure Windows stdout/stderr and PowerShell output to UTF-8 (with `CREATE_NO_WINDOW` to avoid flashing consoles).
   - Fallback to `cp1256` when reading legacy Arabic text files.
   - Respond in the language the user used; keep UI elements `dir="auto"`.
4. **Safe Auto-Updates:** Only accept `https://` release links on official allowlisted hosts (`github.com`, `objects.githubusercontent.com`, `fawri-website.pages.dev`). Never block app startup on network calls.
5. **Event-Driven Core:** Emit structured `AgentEvent` objects from `agent.py` so CLI, FastAPI WebSocket, Desktop UI, and the `Alt+Space` Quick Bar share the exact same core.
6. **Public Repo Hygiene:** `madjedar/fawri` is `PUBLIC` (`MIT`). Never commit private review docs (`fawri_master_review.md`), `.env`, or internal cloud host secrets.
