# spec.md — LocalAgent Technical Specification

## 1. Overview & Goals
Build a fast, modular, offline Windows AI agent controlled via Arabic or English natural language orders. The agent executes real PC tasks locally using Ollama and tool calling, respecting constrained hardware (16 GB DDR4 RAM, Intel i7-8650U, Intel UHD 620).

## 2. Core Boundaries
- **Core Engine (`local_agent/agent.py`, `ollama_client.py`, `config.py`)**
  - Stateless orchestration loop given conversation history, config, and `ToolRegistry`.
  - Emits typed `AgentEvent` updates (`thinking`, `tool_start`, `tool_result`, `assistant_message`, `error`, `done`).
  - Zero UI coupling (future FastAPI/Desktop/Hotkey layers simply subscribe to events).
- **Tool Layer (`local_agent/tools/`)**
  - Each tool defines a Pydantic `args_model`, concise description, and pure handler returning `ToolResult(ok, summary, data, error)`.
  - Schema generation produces Ollama-compatible OpenAI-style function schemas.
- **Safety & Audit Layer (`local_agent/safety.py`)**
  - Persists state under `~/.local-agent/` (configurable via `data_dir` or `LOCAL_AGENT_HOME`):
    - `config.json` — User preferences and active model configuration.
    - `history/actions.jsonl` — Every tool invocation (timestamp, tool name, args, ok, summary).
    - `history/undo.jsonl` — Reversible mutation stack (`write_new`, `overwrite`, `append`, `mkdir`, `move`, `copy`, `trash`, `batch`).
    - `backups/` — Point-in-time file snapshots created before overwriting/appending existing files.

## 3. Pydantic Configuration Schema (`AppConfig`)
- `ollama_url: str = "http://localhost:11434"`
- `fast_model: str = "qwen3:4b"`
- `smart_model: str = "qwen2.5:7b"`
- `active_mode: Literal["fast", "smart"] = "fast"`
- `custom_model: str | None = None`
- `max_steps: int = 12` (1..30)
- `command_timeout_sec: int = 60` (5..600)
- `request_timeout_sec: int = 180` (15..600)
- `temperature: float = 0.2` (0.0..1.5)
- `num_ctx: int = 8192` (2048..32768)
- `disable_thinking_for_fast: bool = True`
- `max_tool_output_chars: int = 6000`
- `data_dir: str | None = None` (defaults to `~/.local-agent`)

## 4. Phase 1 Tool Contracts (14 Tools)

### File Tools (`local_agent/tools/files.py`)
1. `list_directory(path, recursive=False, max_entries=100)` — Lists files & folders with human sizes and ISO timestamps.
2. `search_files(directory, name_pattern="*", extension=None, text_query=None, max_results=50)` — Finds files by glob/ext/optional text match.
3. `read_file(path, start_line=1, end_line=200)` — Reads UTF-8 (fallback `utf-8-sig`, `cp1256`, `latin-1`) text with line numbers, truncated cleanly.
4. `write_file(path, content)` — Creates or overwrites a file (backs up prior file to `backups/` and logs Undo).
5. `append_file(path, content)` — Appends text to a file (backs up prior file to `backups/` and logs Undo).
6. `make_directory(path)` — Creates directory (logs Undo for newly created dir if empty on undo).
7. `move_or_rename(source, destination)` — Moves or renames file/directory (logs Undo).
8. `copy_path(source, destination)` — Copies file/directory (logs Undo so undo sends copy to trash).
9. `delete_to_trash(path)` — Sends file/folder to Windows Recycle Bin via `send2trash` (logs Undo note with original path).
10. `organize_folder(directory, dry_run=False)` — Deterministic organizer grouping top-level files into Arabic/English-clear folders (`Images`, `Documents`, `Videos`, `Audio`, `Archives`, `Code`, `Installers`, `Other`), recording a single Undo `batch` entry so one `undo` restores everything!

### System Tools (`local_agent/tools/system.py`)
11. `run_powershell(command, cwd=None, timeout_sec=60)` — Runs PowerShell (`-NoProfile -NonInteractive`) with forced UTF-8 output and truncation.
12. `run_python_script(code=None, script_path=None, timeout_sec=60)` — Runs inline Python or `.py` file with UTF-8 output and truncation.
13. `open_app_or_path(target, args=None)` — Opens apps by alias (`notepad`, `calc`, `chrome`, `edge`, `explorer`, `code`, `cmd`, `powershell`, `paint`, `word`, `excel`) or launches any file/folder/URL.
14. `close_app(process_name)` — Closes a running Windows process cleanly by name (e.g. `notepad`, `notepad.exe`).
15. `system_info()` — Returns CPU, RAM, disk free space, OS, current user, working directory, and top 8 processes by memory.

*(15 focused tools total — clean coverage without bloating small-model tool schemas.)*

## 5. Pruned Scope (Deferred to Later Phases)
- **Phase 2:** `PDF`, `DOCX`, `XLSX`, `CSV` rich readers/writers, multi-step explicit planning mode, Arabic/English prompt benchmark tuning.
- **Phase 3:** `FastAPI` local daemon (`127.0.0.1`), modern Desktop Chat UI showing live step cards & diff/history drawer, global Hotkey Overlay (`Alt + Space`).
- **Phase 4:** SQLite FTS5 local file search index (RAG), Windows `UI Automation` text-tree control, scheduled recurring tasks.

## 6. CLI Interface (`local_agent/cli.py`)
- `local-agent chat` — Interactive bilingual session with live step rendering and slash commands (`/help`, `/models`, `/mode`, `/model`, `/history`, `/undo`, `/status`, `/clear`, `/exit`).
- `local-agent run "<order>" [--mode fast|smart] [--model NAME] [--max-steps N]` — One-shot task execution.
- `local-agent status` — Ollama connection, installed models, PC RAM/disk, history/undo stats.
- `local-agent models` — Installed Ollama models + recommended bilingual models + pull commands.
- `local-agent history [--limit N]` — Recent execution log.
- `local-agent undo [COUNT]` — Revert recent file mutations.
- `local-agent config [--show | --set KEY=VALUE]` — View/update persistent config.
