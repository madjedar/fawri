# GEMINI.md — LocalAgent Project Brain

## Thesis
**LocalAgent** is a bilingual (Arabic + English) desktop AI PC assistant for Windows. It uses a fast online cloud LLM brain (`Gemini` default via `.env`, plus `Groq` / `OpenAI` / `OpenRouter` / `Custom`) while executing all 30 desktop tools **locally on the PC** with a silent safety net (Windows Recycle Bin, file backups, Undo log, and execution history).

## Tech Stack
- **Language:** Python 3.14+ (`.venv` local virtual environment)
- **LLM Brain (Online-Only):** OpenAI-compatible REST & SSE client (`local_agent/cloud_client.py`) via `httpx`
  - Default: `gemini` (`gemini-3.5-flash-lite`) via `GEMINI_API_KEY` in gitignored `.env`
  - Also supports: `groq`, `openai`, `openrouter`, `custom`
  - Local Ollama models removed per user request (`2026-12-21`).
- **Validation & Schemas:** `pydantic` v2 (strict tool input validation + JSON Schema export)
- **CLI (Phase 1):** `typer` + `rich`
- **Safety Layer:** `send2trash` (Windows Recycle Bin) + JSONL Undo/History logs + overwrite backups
- **Planned Layers:**
  - Phase 2 (Done): Fast-path dispatcher, surgical tool router, streaming output, and 6 document tools (`pypdf`, `python-docx`, `openpyxl`, `fpdf2`, `csv`)
  - Phase 3 (Done): `FastAPI` localhost server (`127.0.0.1:8765`), WebSocket live events, native RTL/LTR Desktop UI & Quick Overlay (`static/`), Windows `RegisterHotKey` (`Alt+Space` / `Ctrl+Alt+Space`), Edge `--app=` frameless launcher (`launch-ui.ps1`)
  - Hybrid Mode (Done): OpenAI-compatible cloud client (`gemini-3.5-flash-lite`, `groq`, `openai`, `openrouter`, `custom`) via gitignored `.env`
  - Phase 4 (Done): Local incremental SQLite FTS5 search index (`search_index.py`), zero-dep Windows `.NET UIAutomationClient` text-tree control (`ui_auto.py`), persistent recurring task scheduler (`scheduler.py` + `Tasks` UI tab).
  - Computer Use (Done): Vision screenshot grounding (`look_at_screen` normalized `0..1000` DPI-aware coords), mouse click/drag/scroll, Arabic-safe clipboard typing, keyboard hotkeys (`Ctrl+B`, `Space`, etc.), `wait_seconds`, `FAILSAFE (0,0)`, and UI/API `Stop` abort (`local_agent/tools/computer_use.py`). Total: **37 tools**.

## Desktop UI Design Tokens (Locked)
- Canvas `#101114` | Surface `#16181d` | Elevated `#1d2027` | Border `#262a33`
- Text `#eceef2` | Muted `#9aa2b1` | Accent `#22a882` | Amber `#d9a441` | Danger `#e05c5c`
- Font stack: `"Segoe UI", "Tahoma", "Noto Sans Arabic", system-ui, sans-serif` (native RTL Arabic, zero external CDNs)

## Folder Conventions
```text
local-agent/
├── GEMINI.md              # Master architecture & rules (this file)
├── spec.md                # Detailed spec, schemas, tool contracts, phased roadmap
├── updates.md             # Chronological living changelog
├── README.md              # Arabic-first quickstart guide
├── requirements.txt       # Pinned compatible dependencies
├── pyproject.toml         # Package metadata & `local-agent` entry point
├── run.ps1                # Convenience launcher using .venv
├── local_agent/
│   ├── __init__.py
│   ├── __main__.py        # python -m local_agent
│   ├── config.py          # Pydantic config (loaded from ~/.local-agent/config.json)
│   ├── safety.py          # Silent safety net: UndoStore, backups, action log
│   ├── ollama_client.py   # Lightweight httpx client for Ollama REST + tool parsing
│   ├── agent.py           # Bilingual ReAct/tool-calling agent loop + event emitter
│   ├── cli.py             # Typer + Rich bilingual CLI
│   └── tools/
│       ├── __init__.py    # ToolRegistry, ToolDef, ToolResult
│       ├── files.py       # File management & smart folder organizer
│       └── system.py      # PowerShell, Python runner, open/close apps, system info
└── tests/
    └── test_phase1.py     # Unit tests for safety, files, registry, client & agent loop
```

## Non-Negotiable Rules
1. **100% Offline:** Never call external cloud APIs or send user files off-machine. Default runtime endpoint is strictly `http://localhost:11434`.
2. **All-Liberty Execution with Silent Safety Net:** Execute tool calls automatically without nagging confirmation prompts (user explicitly requested full liberty), **but** always:
   - Move deletions to Windows Recycle Bin (`send2trash`), never permanent delete in dedicated tools.
   - Snapshot overwritten files into `~/.local-agent/backups/` before overwriting/appending.
   - Append every mutation to `~/.local-agent/history/undo.jsonl` and every tool call to `~/.local-agent/history/actions.jsonl`.
3. **Bilingual First (Arabic + English):**
   - Always configure Windows stdout/stderr and PowerShell output to UTF-8.
   - Fallback to `cp1256` when reading legacy Arabic text files.
   - Respond in the language the user used.
4. **CPU-Friendly Engineering:**
   - Keep system prompt and tool descriptions compact so 3B–4B models stay accurate and fast on CPU.
   - Disable `think` mode for `qwen3` during normal tool-calling turns (with fallback if Ollama ignores/rejects the field).
   - Cap directory listings, search results, and file reads so context never explodes.
   - Support fallback JSON tool-call extraction from assistant text when tiny models fail to emit native `tool_calls`.
5. **Event-Driven Core:** Emit structured `AgentEvent` objects from `agent.py` so CLI, FastAPI WebSocket (Phase 3), Desktop UI, and Hotkey Overlay share the exact same core without rewriting logic.
