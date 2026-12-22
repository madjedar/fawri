"""Zero-dependency Windows UI Automation tools (text accessibility tree, no screenshots)."""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any, Literal

from pydantic import BaseModel, Field

from local_agent.tools import ToolRegistry, ToolResult


def _run_uia_ps(script: str, env_vars: dict[str, str] | None = None, timeout: int = 20) -> tuple[bool, Any, str]:
    env = os.environ.copy()
    if env_vars:
        env.update(env_vars)
    preamble = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes; "
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", preamble + script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired:
        return False, None, f"UI Automation timed out ({timeout}s)"

    stdout = proc.stdout.strip()
    stderr = proc.stderr.strip()
    if proc.returncode != 0:
        return False, None, stderr or stdout or f"exit {proc.returncode}"
    if not stdout:
        return True, None, ""
    try:
        return True, json.loads(stdout), ""
    except json.JSONDecodeError:
        return True, stdout, ""


class EmptyUiArgs(BaseModel):
    pass


class InspectWindowArgs(BaseModel):
    window_title: str = Field(description="Part of the window title (case-insensitive).")
    max_controls: int = Field(default=60, ge=5, le=200)


class ControlActionArgs(BaseModel):
    window_title: str = Field(description="Part of the target window title.")
    control_name: str = Field(description="Exact or partial text/name of the button, menu, or input field.")
    action: Literal["click", "type"] = Field(default="click")
    text: str | None = Field(default=None, description="Text to enter when action='type'.")


def register_ui_auto_tools(registry: ToolRegistry) -> None:
    """Register native Windows UI Automation text-tree tools."""

    def list_open_windows(_args: EmptyUiArgs) -> ToolResult:
        script = r"""
$root = [System.Windows.Automation.AutomationElement]::RootElement
$wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
$out = @()
foreach ($w in $wins) {
    $name = $w.Current.Name
    if ([string]::IsNullOrWhiteSpace($name)) { continue }
    $pidVal = $w.Current.ProcessId
    $procName = ""
    try { $procName = (Get-Process -Id $pidVal -ErrorAction SilentlyContinue).ProcessName } catch {}
    $out += @{ title = $name; process = $procName; pid = $pidVal }
}
ConvertTo-Json -InputObject $out -Compress
"""
        ok, data, err = _run_uia_ps(script)
        if not ok:
            return ToolResult(ok=False, summary="تعذّر قراءة النوافذ المفتوحة.", error=err)
        wins = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
        return ToolResult(
            ok=True,
            summary=f"تم العثور على {len(wins)} نافذة مفتوحة.",
            data={"windows": wins},
        )

    def inspect_window_controls(args: InspectWindowArgs) -> ToolResult:
        script = r"""
$needle = $env:LA_WIN.ToLower()
$maxN = [int]$env:LA_MAX
$root = [System.Windows.Automation.AutomationElement]::RootElement
$wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
$target = $null
foreach ($w in $wins) {
    if ($w.Current.Name -and $w.Current.Name.ToLower().Contains($needle)) { $target = $w; break }
}
if ($null -eq $target) {
    ConvertTo-Json -InputObject @{ found = $false; controls = @() } -Compress
    exit 0
}
$elems = $target.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$out = @()
$allowed = @("Button","Edit","MenuItem","ListItem","TabItem","CheckBox","RadioButton","ComboBox","Hyperlink","Text","Document")
foreach ($el in $elems) {
    if ($out.Count -ge $maxN) { break }
    $ctype = $el.Current.ControlType.ProgrammaticName -replace '^ControlType\.', ''
    $nm = $el.Current.Name
    if ([string]::IsNullOrWhiteSpace($nm)) { continue }
    if ($allowed -contains $ctype) {
        $out += @{ type = $ctype; name = $nm.Substring(0, [Math]::Min(80, $nm.Length)); automation_id = $el.Current.AutomationId }
    }
}
ConvertTo-Json -InputObject @{ found = $true; title = $target.Current.Name; controls = $out } -Compress
"""
        ok, data, err = _run_uia_ps(script, {"LA_WIN": args.window_title, "LA_MAX": str(args.max_controls)})
        if not ok:
            return ToolResult(ok=False, summary="تعذّر فحص عناصر النافذة.", error=err)
        if not isinstance(data, dict) or not data.get("found"):
            return ToolResult(ok=False, summary=f"لم يتم العثور على نافذة تطابق '{args.window_title}'.", error="Window not found")
        ctrls = data.get("controls") or []
        return ToolResult(
            ok=True,
            summary=f"تمت قراءة {len(ctrls)} عنصر من نافذة '{data.get('title')}'.",
            data=data,
        )

    def click_or_type_control(args: ControlActionArgs) -> ToolResult:
        if args.action == "type" and args.text is None:
            return ToolResult(ok=False, summary="يجب تمرير text عند اختيار action='type'.", error="Missing text")

        script = r"""
$winNeedle = $env:LA_WIN.ToLower()
$ctrlNeedle = $env:LA_CTRL.ToLower()
$action = $env:LA_ACT
$textVal = $env:LA_TEXT
$root = [System.Windows.Automation.AutomationElement]::RootElement
$wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
$target = $null
foreach ($w in $wins) {
    if ($w.Current.Name -and $w.Current.Name.ToLower().Contains($winNeedle)) { $target = $w; break }
}
if ($null -eq $target) {
    ConvertTo-Json -InputObject @{ ok = $false; error = "Window not found" } -Compress
    exit 0
}
$elems = $target.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$match = $null
foreach ($el in $elems) {
    $nm = $el.Current.Name
    if ($nm -and $nm.ToLower().Contains($ctrlNeedle)) { $match = $el; break }
}
if ($null -eq $match) {
    ConvertTo-Json -InputObject @{ ok = $false; error = "Control not found" } -Compress
    exit 0
}
if ($action -eq "click") {
    $inv = $null
    $sel = $null
    $tog = $null
    if ($match.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$inv)) {
        $inv.Invoke()
        ConvertTo-Json -InputObject @{ ok = $true; method = "invoke"; control = $match.Current.Name } -Compress
    } elseif ($match.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$tog)) {
        $tog.Toggle()
        ConvertTo-Json -InputObject @{ ok = $true; method = "toggle"; control = $match.Current.Name } -Compress
    } elseif ($match.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$sel)) {
        $sel.Select()
        ConvertTo-Json -InputObject @{ ok = $true; method = "select"; control = $match.Current.Name } -Compress
    } else {
        ConvertTo-Json -InputObject @{ ok = $false; error = "Control does not support click/invoke" } -Compress
    }
} else {
    $valPat = $null
    if ($match.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$valPat)) {
        $valPat.SetValue($textVal)
        ConvertTo-Json -InputObject @{ ok = $true; method = "set_value"; control = $match.Current.Name } -Compress
    } else {
        ConvertTo-Json -InputObject @{ ok = $false; error = "Control does not support ValuePattern text input" } -Compress
    }
}
"""
        ok, data, err = _run_uia_ps(
            script,
            {
                "LA_WIN": args.window_title,
                "LA_CTRL": args.control_name,
                "LA_ACT": args.action,
                "LA_TEXT": args.text or "",
            },
        )
        if not ok:
            return ToolResult(ok=False, summary="تعذّر تنفيذ إجراء UI Automation.", error=err)
        if not isinstance(data, dict) or not data.get("ok"):
            return ToolResult(
                ok=False,
                summary=f"لم ينجح الإجراء على '{args.control_name}'.",
                error=str((data or {}).get("error", err) if isinstance(data, dict) else err),
            )
        return ToolResult(
            ok=True,
            summary=f"تم تنفيذ '{args.action}' على '{data.get('control')}' ({data.get('method')}).",
            data=data,
        )

    registry.register(
        name="list_open_windows",
        description="List currently open Windows desktop windows (title, process, PID).",
        args_model=EmptyUiArgs,
        handler=list_open_windows,
    )
    registry.register(
        name="inspect_window_controls",
        description="Read text accessibility controls (buttons, edits, tabs, labels) of a window without screenshots.",
        args_model=InspectWindowArgs,
        handler=inspect_window_controls,
    )
    registry.register(
        name="click_or_type_control",
        description="Click a button/menu or type text into an edit field inside a desktop window via UI Automation.",
        args_model=ControlActionArgs,
        handler=click_or_type_control,
    )
